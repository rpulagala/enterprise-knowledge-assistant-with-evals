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


def _of_traceback(text: str) -> dict[str, object]:
    """Its exception and the places in the code. The message can hold anything, such as the address of a database."""
    frames = re.findall(r'^  File "([^"\n]+)", line (\d+), in (\S+)$', text, re.MULTILINE)
    # The exception is named on the first line after the frames, which are indented. A message can have more lines.
    after = re.split(r"^  File .*\n(?:    .*\n)*", text, flags=re.MULTILINE)[-1]
    name = re.match(r"([A-Za-z_][\w.]*)(?::|$)", after)
    places = [_place(traceback.FrameSummary(file, int(number), function)) for file, number, function in frames[-6:]]
    return {"exception": name[1].rpartition(".")[2] if name else "unknown", "at": places}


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
            if text.startswith("Traceback "):
                line |= _of_traceback(text)
            else:
                line["message"] = text[:200]  # its own fixed sentences, such as "Application startup complete."
        else:
            line["place"] = f"{record.module}:{record.lineno}"
        if record.exc_info and record.exc_info[0]:
            line["exception"] = record.exc_info[0].__name__
            line["at"] = [_place(frame) for frame in traceback.extract_tb(record.exc_info[2])[-6:]]
        return json.dumps(line, ensure_ascii=False)
