"""The real API with a stand-in that takes as long as the model did. Only for load tests on this computer.

THIS MEASURES OUR OWN SYSTEM AND NOT THE MODEL PROVIDER. The delay is a random number, so a provider that slows down, limits
requests or fails under load does not show here.

The delays follow what docs/experiments.md and the report of run 1 say about 150 answers of Claude Sonnet 5.6: 95% took at
most 3.35 s, and 17 of 150 took more than 3 s. A lognormal curve through those two points has its middle at 2.2 s.
The times of the single answers were not used. Run 1 sent one question at a time.
"""
from __future__ import annotations

import os
import random
import time

import httpx2 as httpx

from engine import gateway
from ops.server import api as app  # noqa: F401 - uvicorn starts it from here, with the slow model below

MEDIAN, SPREAD, LONGEST = 2.21, 0.254, 8.0  # seconds, sigma of the logarithm, seconds

if os.environ.get("ASSISTANT_STAND_IN") != "1":
    raise RuntimeError("the load test runs with the stand-in only, set ASSISTANT_STAND_IN=1")
_inner = gateway.get_transport()
_random = random.Random(7)  # noqa: S311 - a delay, not a secret


def _slow(request: httpx.Request) -> httpx.Response:
    time.sleep(min(LONGEST, MEDIAN * _random.lognormvariate(0, SPREAD)))
    request.read()
    return _inner.handle_request(request)


gateway.set_transport(httpx.MockTransport(_slow))
