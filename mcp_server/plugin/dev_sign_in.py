"""DEVELOPMENT ONLY. Signs in as a test person and prints the header that Claude Code sends with each request.

Claude Code runs this as the headersHelper of the server, at each connection and again after a 401, so no token is stored.
The person is the argument, or FERNHOLLOW_TEST_PERSON, or test-us.

It uses the standard library only, so any Python 3 works. Microsoft Entra replaces it in Phase 6.
"""
import json
import os
import sys
import urllib.parse
import urllib.request

if __name__ == "__main__":
    person = sys.argv[1] if len(sys.argv) > 1 else os.environ.get("FERNHOLLOW_TEST_PERSON", "test-us")
    server = urllib.parse.urlsplit(os.environ.get("CLAUDE_CODE_MCP_SERVER_URL", "http://127.0.0.1:8010/mcp"))
    if server.scheme != "http" or server.hostname not in ("127.0.0.1", "localhost"):
        sys.exit("the development sign-in only works with a server on this computer")
    request = urllib.request.Request(
        f"http://{server.netloc}/auth/dev-sign-in", json.dumps({"subject": person}).encode(),
        {"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=8) as reply:  # noqa: S310 - the scheme was checked above
            token = json.load(reply)["token"]
    except OSError as error:
        sys.exit(f"sign-in failed: {error}")
    print(json.dumps({"Authorization": "Bearer " + token}))
