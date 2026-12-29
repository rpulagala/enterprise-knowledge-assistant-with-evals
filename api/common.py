"""What the console routes share: who may call them, errors that say what to do, and whose text a reply may hold."""

from __future__ import annotations

from collections.abc import Callable
from decimal import Decimal
from typing import Annotated

from fastapi import Depends, HTTPException, Request
from fastapi.responses import Response
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from api.auth import SignedIn
from engine import Employee
from engine.operations.access import PROJECT, STAFF, require, require_decided
from engine.operations.documents import Conflict
from evals.runner import TestSplitRefused

Id = Annotated[int, Field(gt=0, lt=2**63)]
# There is no default on purpose. Whoever starts something that costs money says how much it may cost.
Ceiling = Annotated[Decimal, Field(gt=0, le=50, decimal_places=4, description="Dollars. The work stops when it is reached")]


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Problem(BaseModel):
    detail: str


class ConsoleRoute(APIRoute):
    """Exists only if its reply says of every text that no colleague wrote it, or that a Reader has decided who may see it
    (engine/operations/access.py). Turns the refusals of the engine into statuses, whose messages never repeat stored text."""

    def __init__(self, path: str, endpoint: Callable, **options: object) -> None:
        super().__init__(path, endpoint, **options)
        if self.status_code != 204:  # without a model anything could be in the reply
            require_decided(self.response_model or object, f"{', '.join(sorted(self.methods))} {path}")

    def get_route_handler(self) -> Callable:
        answer = super().get_route_handler()

        async def handle(request: Request) -> Response:
            try:
                return await answer(request)
            except (ValidationError, UnicodeError):
                raise  # a fault of ours, and its message can hold data
            except Conflict as error:
                raise HTTPException(409, str(error)) from None
            except TestSplitRefused as error:
                raise HTTPException(409, str(error)) from None
            except PermissionError as error:
                raise HTTPException(403, str(error)) from None
            except ValueError as error:
                raise HTTPException(422, str(error)) from None

        return handle


def _staff(employee: SignedIn) -> Employee:
    return require(employee, STAFF)


def _project(employee: SignedIn) -> Employee:
    return require(employee, PROJECT)


Staff = Annotated[Employee, Depends(_staff)]  # a reviewer or the project team
ProjectTeam = Annotated[Employee, Depends(_project)]
