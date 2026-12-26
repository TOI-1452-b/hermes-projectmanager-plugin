"""Pm-ai-hub, REST half: served under ``/api/plugins/pm-hub``."""

import importlib.util
import time
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, HTTPException
from hermes_sdk.services import DashboardServices
from pydantic import BaseModel


def _load_store():
    # Hermes loads this file on its own, not as part of the package, so relative imports do not work.
    # The name prefix lets Hermes drop the module together with this one when the plugin is updated.
    spec = importlib.util.spec_from_file_location(f"{__name__}_store", Path(__file__).with_name("store.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


store = _load_store()

# An answer waits while the agent is still busy, and gets lost if the page closes before sending it.
# After this long the page offers to send it again. A second copy never runs twice.
_LATE_MS = 30_000


class Answer(BaseModel):
    decision: Literal["approved", "denied"]


class Priority(BaseModel):
    priority: Literal["urgent", "high", "normal"]


def _for_page(row: dict) -> dict:
    """The row, with the message the page still has to send into the agent's session."""
    if row["status"] != "with_pm" or row["delivered_at"] is not None:
        return row
    return {**row, "delivery": {
        "message": store.answer_message(row),
        "submission_id": store.answer_submission(row),
        "late": time.time() * 1000 - row["answered_at"] > _LATE_MS,
    }}


class Backend:
    def build_router(self, dashboard: DashboardServices) -> APIRouter:
        router = APIRouter()

        @router.get("/pings")
        def pings() -> dict:
            return {"pings": store.list_pings(store.database(dashboard.services.profile_home))}

        def database() -> Path:
            return store.database(dashboard.services.profile_home)

        def changed(row: dict | None, refusal: str) -> dict:
            if row is None:
                raise HTTPException(409, refusal)
            try:
                dashboard.services.events.emit("requests.changed", {"id": row["id"]})
            except RuntimeError:
                pass  # Other open pages find the change on their next poll.
            return {"request": _for_page(row)}

        @router.get("/requests")
        def requests() -> dict:
            path = database()
            return {"requests": [_for_page(row) for row in store.list_requests(path)],
                    "projects": store.list_projects(path)}

        @router.post("/requests/{request}/answer")
        def answer(request: int, body: Answer) -> dict:
            return changed(store.answer_request(database(), request, body.decision),
                           "This request already has an answer.")

        @router.post("/requests/{request}/priority")
        def priority(request: int, body: Priority) -> dict:
            return changed(store.set_request_priority(database(), request, body.priority),
                           "This request is already done.")

        return router


dashboard_backend = Backend()
