"""python -m mcp_server [--port 8010]. It only listens on this computer.

It starts the server of ops/server.py, so the off switch works and no log holds what a person typed.
"""
import argparse

import uvicorn

from engine.settings import ROOT

if __name__ == "__main__":
    parser = argparse.ArgumentParser(prog="python -m mcp_server", description=__doc__)
    parser.add_argument("--port", type=int, default=8010)
    uvicorn.run("ops.server:claude_code", factory=True, host="127.0.0.1", port=parser.parse_args().port,
                log_config=str(ROOT / "ops/logging.json"))
