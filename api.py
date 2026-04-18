"""Minimal FastAPI read API over the netwatch SQLite DB.

Run (same host as the agent, same ``Settings.db_path``)::

    pip install fastapi uvicorn
    uvicorn api:app --host 127.0.0.1 --port 8765
"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import FastAPI, HTTPException

from config import Settings, targets_from_config
from storage import Storage

logger = logging.getLogger("netwatch.api")

_settings = Settings.from_env()
_storage = Storage(_settings.db_path)

app = FastAPI(title="netwatch", version="1", docs_url="/docs", redoc_url=None)


@app.get("/events")
def get_events() -> list[dict[str, Any]]:
    """Last 100 outage events (newest first)."""
    try:
        return _storage.get_last_events(100)
    except Exception as exc:
        logger.exception("get_events failed")
        raise HTTPException(status_code=503, detail="storage_unavailable") from exc


@app.get("/status")
def get_status() -> list[dict[str, Any]]:
    """Per-target connectivity from latest ``ping_samples`` row."""
    try:
        names = [t.name for t in targets_from_config() if t.enabled]
        return _storage.get_status_snapshot(names)
    except Exception as exc:
        logger.exception("get_status failed")
        raise HTTPException(status_code=503, detail="storage_unavailable") from exc
