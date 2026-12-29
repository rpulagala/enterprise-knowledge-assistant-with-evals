"""Structured logs, one JSON object on a line, without anything a person typed.

  uvicorn ops.server:api --log-config ops/logging.json

What may hold personal data never reaches a line:
- the path of a request. A route's own words stay and every other part becomes {}, so "/sections/my ssn is ..." is "/sections/{}"
- the query string and the address of the caller
- the message of an exception. Only its type and the places in the code are written, also where uvicorn hands over the whole
  traceback as text because a server could not start. A server says why in a message of its own, see api/main.py
- the text of a message from a library, because a library may log a whole request. Its logger, level and place are written
Messages of this project are written, because they name kinds of failure and never a question. They pass through
remove_identifiers() as well, in case one breaks that rule.
"""
from __future__ import annotations

import json
import logging
import re
import sys
import traceback
from datetime import UTC, datetime
from pathlib import Path

from engine.privacy import remove_identifiers

OURS = ("api", "engine", "mcp_server", "evals", "ops")
ALWAYS_KNOWN = {"mcp", "auth", "dev-sign-in"}  # of mcp_server, which has no list of routes to read
METHODS = {"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"}  # a caller can invent one
ROOT = str(Path(__file__).resolve().parent.parent)


def _words_of_routes() -> set[str]:
    """The fixed parts of every route of the API, read from the app that is running."""
    app = getattr(sys.modules.get("api.main"), "app", None)
    paths = app.openapi()["paths"] if app else ()
    return ALWAYS_KNOWN | {part for path in paths for part in path.split("/") if part and "{" not in part}


def route_of(path: str) -> str:
    """The path without what the caller put into it."""
    known = _words_of_routes()
    parts = [part for part in path.split("?")[0].split("/") if part]
    # An unknown path can have any number of parts, and their count says nothing useful.
    return "/" + "/".join(part if part in known else "{}" for part in parts[:6])


def _place(frame: traceback.FrameSummary) -> str:
    return f"{frame.filename.removeprefix(ROOT + '/').split('site-packages/')[-1]}:{frame.lineno} {frame.name}"


_FRAME = re.compile(r'  File "([^"\n]+)", line (\d+), in (\S+)$')
_UNDER_A_FRAME = re.compile(r"    |  \[Previous line repeated \d+ more times?\]$")


def _of_traceback(text: str) -> dict[str, object]:
    """Its exception and the places in the code. The message can hold anything, such as the address of a database.

    It is read from the top and only as far as the name of the first exception. Everything after that name can be part of a
    message or a note, also what looks like a frame. Of a chain of exceptions this is the first one, which caused the others."""
    places, name = [], None
    lines = text.splitlines()
    if lines and lines[0] == "Traceback (most recent call last):":
        for line in lines[1:]:
            if frame := _FRAME.match(line):
                places.append(_place(traceback.FrameSummary(frame[1], int(frame[2]), frame[3])))
            elif not _UNDER_A_FRAME.match(line):
                name = re.match(r"([A-Za-z_][\w.]*)(?::|$)", line)
                break
    return {"exception": name[1].rpartition(".")[2] if name else "unknown", "at": places[-6:]}


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        line: dict[str, object] = {
            "time": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname.lower(),
            "logger": record.name,
        }
        if record.name == "uvicorn.access" and isinstance(record.args, tuple) and len(record.args) == 5:
            _, method, path, _, status = record.args
            method = method if method in METHODS else "{}"
            line |= {"event": "request", "method": method, "route": route_of(str(path)), "status": int(str(status))}
        elif record.name.split(".")[0] in OURS:
            line["message"] = remove_identifiers(record.getMessage()).text
        elif record.name == "uvicorn.error" and not record.args and not record.exc_info:
            text = str(record.msg)
            if "\n" in text.strip() or "Traceback " in text:  # its own sentences have one line
                line |= _of_traceback(text)
            else:
                line["message"] = text[:200]  # its own fixed sentences, such as "Application startup complete."
        else:
            line["place"] = f"{record.module}:{record.lineno}"
        if record.exc_info and record.exc_info[0]:
            line["exception"] = record.exc_info[0].__name__
            line["at"] = [_place(frame) for frame in traceback.extract_tb(record.exc_info[2])[-6:]]
        return json.dumps(line, ensure_ascii=False)
