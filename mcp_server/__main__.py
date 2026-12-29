"""python -m mcp_server [--port 8010]. It only listens on this computer."""
import argparse

import uvicorn

from mcp_server.app import create_app

if __name__ == "__main__":
    parser = argparse.ArgumentParser(prog="python -m mcp_server", description=__doc__)
    parser.add_argument("--port", type=int, default=8010)
    uvicorn.run(create_app(), host="127.0.0.1", port=parser.parse_args().port)
