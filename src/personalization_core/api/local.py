"""Local-only SQLite Web UI factory."""

from __future__ import annotations

import os
from pathlib import Path

from fastapi import FastAPI

from personalization_core.sdk.async_client import PersonalizationEngine

from .app import create_app
from .auth import TokenAuthenticator


def create_local_web_app() -> FastAPI:
    """Create the browser UI backed by a local SQLite database.

    The UI routes are intentionally opt-in and do not replace the authenticated
    ``/v1`` API. Bind this factory to localhost unless an external auth layer is
    added by the caller.
    """

    database_path = Path(os.environ.get("PERSONALIZATION_DB", "personalization.db"))
    api_key = os.environ.get("LOCAL_WEB_API_KEY", "local-development-key")
    tenant_id = os.environ.get("LOCAL_WEB_TENANT", "local")
    engine = PersonalizationEngine.from_sqlite(database_path)
    return create_app(
        engine=engine,
        authenticator=TokenAuthenticator({api_key: tenant_id}),
        job_worker_enabled=True,
        job_worker_limit=1,
        job_worker_poll_interval=0.25,
        local_web_enabled=True,
    )


def main() -> None:
    import uvicorn

    uvicorn.run(
        "personalization_core.api.local:create_local_web_app",
        factory=True,
        host=os.environ.get("LOCAL_WEB_HOST", "127.0.0.1"),
        port=int(os.environ.get("LOCAL_WEB_PORT", "8000")),
    )
