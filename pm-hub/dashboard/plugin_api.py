"""Pm-ai-hub, REST half: served under ``/api/plugins/pm-hub``."""

import importlib.util
from pathlib import Path

from fastapi import APIRouter
from hermes_sdk.services import DashboardServices


def _load_store():
    # Hermes loads this file on its own, not as part of the package, so relative imports do not work.
    # The name prefix lets Hermes drop the module together with this one when the plugin is updated.
    spec = importlib.util.spec_from_file_location(f"{__name__}_store", Path(__file__).with_name("store.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


store = _load_store()


class Backend:
    def build_router(self, dashboard: DashboardServices) -> APIRouter:
        router = APIRouter()

        @router.get("/pings")
        def pings() -> dict:
            return {"pings": store.list_pings(store.database(dashboard.services.profile_home))}

        return router


dashboard_backend = Backend()
