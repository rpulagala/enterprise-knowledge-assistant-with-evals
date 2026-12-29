"""Database connections. Whatever an employee can trigger uses ask_connection().

Connections are kept and used again, because opening one for each query is slow and uses up the ports of the machine. Each
role has its own pool, so a connection with full rights can never be handed to the code that answers an employee. Nothing
waits for a database that is down: a connection is opened by the caller, who sees at once that it was refused. Nobody who
asks waits long for one that hangs either, because an urgent question must get its phone numbers. See Limits.
"""
from __future__ import annotations

import atexit
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass

import psycopg
from psycopg.pq import TransactionStatus
from psycopg.rows import dict_row
from psycopg_pool import PoolTimeout

from engine.settings import database_url, worker_threads

ASK_ROLE = "knowledge_ask"
WAIT = 5  # seconds for a free connection, and for a server that does not reply
KEEP = 60  # seconds that an unused connection stays open
OWNER_CONNECTIONS = 20
ASK_CONNECTIONS = (10, 25)  # the fewest and the most
type Connection = psycopg.Connection[dict]


@dataclass(frozen=True)
class Limits:
    """Seconds. The server keeps the first two. It cannot keep them if it is frozen or the network is gone, so this side stops
    waiting as well: soon where a reply is due at once, and otherwise a moment after the server should have given up."""

    statement: float = 5
    lock: float = 2
    connect: int = 3
    check: float = 2  # for a kept connection to show that it still works
    grace: float = 1


class _Waiting(psycopg.Connection):
    """A connection that waits for a reply only as long as patience says. After that it is closed, because the reply could still
    come and would be taken for the one to the next statement."""

    patience: float | None = None

    def wait(self, gen, *args, timeout: float | None = None, **kwargs):
        try:
            return super().wait(gen, *args, timeout=timeout or self.patience, **kwargs)
        except psycopg.OperationalError:
            if self.pgconn.transaction_status == TransactionStatus.ACTIVE:  # it was still waiting
                self.pgconn.finish()
            raise


class ConnectionPool:
    """Connections to one database in one role, for use by several threads. The arguments are those of psycopg_pool.

    That pool is not used, because it opens connections in the background and lets the caller wait for its whole timeout
    when the server is down. An employee in an emergency would wait with it.
    """

    def __init__(
        self,
        url: str,
        *,
        role: str | None = None,
        min_size: int = 0,
        max_size: int = 10,
        timeout: float = WAIT,
        open: bool = True,
        limits: Limits | None = None,
    ) -> None:
        self.url, self.min_size, self.timeout, self.limits = url, min_size, timeout, limits
        # Run on every connection before it is lent, so nothing that the last user set reaches the next one. It also shows
        # that the server is still there. RESET ALL leaves the role alone, so that is set as well.
        self._clean = f"SELECT pg_advisory_unlock_all(); RESET ALL; {f'SET ROLE {role}' if role else 'RESET ROLE'}"
        if limits:
            self._clean += f"; SET statement_timeout = {round(limits.statement * 1000)}"
            self._clean += f"; SET lock_timeout = {round(limits.lock * 1000)}"
        self._free = threading.BoundedSemaphore(max_size)
        self._lock = threading.Lock()
        self._idle: list[tuple[float, Connection]] = []  # the last one used is at the end
        self._closed = not open

    @contextmanager
    def connection(self) -> Iterator[Connection]:
        """One transaction. It is stored if the block ends well and undone if it does not."""
        if not self._free.acquire(timeout=self.timeout):
            raise PoolTimeout("every database connection is in use")
        try:
            connection = self._take()
            try:
                yield connection
                connection.commit()
            except BaseException:
                with suppress(psycopg.Error):
                    connection.rollback()
                raise
            finally:
                self._give_back(connection)
        finally:
            self._free.release()

    def _take(self) -> Connection:
        while True:
            with self._lock:
                if not self._idle:
                    break
                _, connection = self._idle.pop()
            try:
                return self._prepare(connection)
            except psycopg.Error:  # the server went away or restarted, so the others are as dead as this one
                connection.close()
                self._drop(older_than=0, keep=0)
        # No prepared statements: they break when a migration changes a table that a kept connection has read.
        connect_timeout = self.limits.connect if self.limits else WAIT
        connection = _Waiting.connect(self.url, row_factory=dict_row, connect_timeout=connect_timeout, prepare_threshold=None)
        try:
            return self._prepare(connection)
        except BaseException:
            connection.close()
            raise

    def _prepare(self, connection: Connection) -> Connection:
        connection.patience = self.limits.check if self.limits else None
        connection.autocommit = True
        connection.execute(self._clean)
        connection.autocommit = False
        connection.patience = self.limits.statement + self.limits.grace if self.limits else None
        connection.row_factory = dict_row
        return connection

    def _give_back(self, connection: Connection) -> None:
        if self._closed or connection.closed or connection.info.transaction_status != TransactionStatus.IDLE:
            connection.close()
            return
        with self._lock:
            self._idle.append((time.monotonic(), connection))
        self._drop(older_than=KEEP, keep=self.min_size)

    def _drop(self, older_than: float, keep: int) -> None:
        limit = time.monotonic() - older_than
        with self._lock:
            most = max(0, len(self._idle) - keep)
            count = sum(since <= limit for since, _ in self._idle[:most])
            old, self._idle = self._idle[:count], self._idle[count:]
        for _, connection in old:
            connection.close()

    def close(self) -> None:
        """Close what is idle now, and the rest when it comes back."""
        self._closed = True
        self._drop(older_than=0, keep=0)


_pools: dict[tuple[str, str | None], ConnectionPool] = {}
_pools_lock = threading.Lock()


def _pool(url: str, role: str | None, most: int, limits: Limits | None = None) -> ConnectionPool:
    with _pools_lock:
        if (url, role) not in _pools:
            _pools[url, role] = ConnectionPool(url, role=role, max_size=most, limits=limits)
        return _pools[url, role]


def pool_sizes() -> tuple[int, int]:
    """The most connections of one process, as (ask, owner). They follow from the number of worker threads.

    One for eight threads is plenty, because a question holds a connection for a few milliseconds, and never while the model
    writes. Whoever finds none free waits for up to WAIT seconds. The upper limit keeps the API and the Claude Code server
    together below the 97 connections that a standard Postgres gives to ordinary users, whatever the number of threads.
    """
    fewest, most = ASK_CONNECTIONS
    return min(most, max(fewest, worker_threads() // 8)), OWNER_CONNECTIONS


def _ask_pool(url: str) -> ConnectionPool:
    return _pool(url, ASK_ROLE, pool_sizes()[0], Limits())


def _owner_pool(url: str) -> ConnectionPool:
    return _pool(url, None, pool_sizes()[1])


@contextmanager
def owner_connection() -> Iterator[Connection]:
    """Full rights, for loading, evaluation and operations. Never use it to answer an employee."""
    with _owner_pool(database_url()).connection() as connection:
        yield connection


@contextmanager
def ask_connection() -> Iterator[Connection]:
    """A transaction as a role that cannot read test queries, reference answers, runs or scores."""
    with _ask_pool(database_url()).connection() as connection:
        yield connection


@atexit.register
def close_pools() -> None:
    """Close every connection. The next call opens new ones."""
    with _pools_lock:
        pools = list(_pools.values())
        _pools.clear()
    for pool in pools:
        pool.close()
