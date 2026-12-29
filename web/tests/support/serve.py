"""TEST DATA ONLY. Starts the real API on a test database, with the stand-in and the scripted replies of the Ask screen.

DATABASE_URL=... python web/tests/support/serve.py PORT
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parents[2]), str(HERE)]
if "/kb_e2e_" not in os.environ.get("DATABASE_URL", ""):
    sys.exit("serve.py runs only on a database made by database.py")
# Set before anything reads .env, so a real key is never used here.
os.environ |= {
    "ASSISTANT_ENV": "development",
    "ASSISTANT_DEV_SIGN_IN": "1",
    "ASSISTANT_STAND_IN": "1",
    "OPENROUTER_API_KEY": "stand-in-key",
    "ANTHROPIC_API_KEY": "",
    "ASSISTANT_OFF_FILE": os.environ.get("ASSISTANT_OFF_FILE") or "/nonexistent/off",  # never the switch of this computer
}

import httpx2 as httpx  # noqa: E402
import uvicorn  # noqa: E402
from scripted import answer_on_the_ask_screen  # noqa: E402

from engine import gateway  # noqa: E402
from ops.server import api  # noqa: E402

gateway.set_transport(httpx.MockTransport(answer_on_the_ask_screen))
uvicorn.run(api, host="127.0.0.1", port=int(sys.argv[1]), log_level="warning", log_config="ops/logging.json")
