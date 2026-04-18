"""SQLite persistence: raw ping samples and outage lifecycle events."""

from __future__ import annotations

import logging
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Generator, Iterable, Mapping, Sequence

_SCHEMA = """
CREATE TABLE IF NOT EXISTS ping_samples (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    target_name TEXT NOT NULL,
    host TEXT NOT NULL,
    ok INTEGER NOT NULL,
    latency_ms REAL,
    detail TEXT
);
CREATE INDEX IF NOT EXISTS idx_ping_samples_ts ON ping_samples (ts);
CREATE INDEX IF NOT EXISTS idx_ping_samples_target ON ping_samples (target_name, ts);

CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    target TEXT NOT NULL,
    event_type TEXT NOT NULL CHECK (event_type IN ('OUTAGE_START', 'OUTAGE_END')),
    timestamp TEXT NOT NULL,
    duration_seconds REAL
);
CREATE INDEX IF NOT EXISTS idx_events_target_id ON events (target, id);
"""

_EVENT_TYPES: frozenset[str] = frozenset({"OUTAGE_START", "OUTAGE_END"})

logger = logging.getLogger(__name__)


def _normalize_timestamp(value: str | datetime) -> str:
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc).isoformat()
    return str(value)


class Storage:
    """Thread-safe SQLite access (one lock for all reads and writes)."""

    def __init__(self, db_path: Path) -> None:
        self._db_path = db_path
        self._lock = threading.Lock()
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self._db_path, timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        return conn

    def _init_schema(self) -> None:
        try:
            with self._lock:
                with self._connect() as conn:
                    conn.executescript(_SCHEMA)
        except sqlite3.Error:
            logger.exception("schema init failed for %s", self._db_path)
            raise

    @contextmanager
    def _conn(self) -> Generator[sqlite3.Connection, None, None]:
        with self._lock:
            with self._connect() as conn:
                yield conn
                conn.commit()

    def save_event(self, event: Mapping[str, Any]) -> int:
        """
        Insert one outage event. ``event`` keys: ``target``, ``event_type``,
        ``timestamp`` (ISO string or datetime), optional ``duration_seconds`` (for
        ``OUTAGE_END``; omit or null for ``OUTAGE_START``).
        Returns the new row ``id``, or ``-1`` on SQLite / validation errors.
        """
        try:
            target = str(event["target"])
            event_type = str(event["event_type"]).upper()
            if event_type not in _EVENT_TYPES:
                raise ValueError(f"event_type must be one of {_EVENT_TYPES}, got {event_type!r}")
            ts = _normalize_timestamp(event["timestamp"])
        except (KeyError, TypeError, ValueError) as exc:
            logger.warning("save_event invalid payload: %s", exc)
            return -1
        duration: float | None
        if "duration_seconds" in event and event["duration_seconds"] is not None:
            try:
                duration = float(event["duration_seconds"])
            except (TypeError, ValueError):
                logger.warning("save_event invalid duration_seconds")
                return -1
        else:
            duration = None
        if event_type == "OUTAGE_START" and duration is not None:
            logger.warning("OUTAGE_START must not include duration_seconds")
            return -1
        try:
            with self._conn() as conn:
                cur = conn.cursor()
                cur.execute(
                    """
                    INSERT INTO events (target, event_type, timestamp, duration_seconds)
                    VALUES (?, ?, ?, ?)
                    """,
                    (target, event_type, ts, duration),
                )
                return int(cur.lastrowid)
        except sqlite3.Error:
            logger.exception("save_event failed for target=%s type=%s", target, event_type)
            return -1

    def get_last_events(self, limit: int) -> list[dict[str, Any]]:
        """Most recent events first (each row is a plain ``dict``)."""
        if limit < 1:
            return []
        try:
            with self._conn() as conn:
                cur = conn.execute(
                    """
                    SELECT id, target, event_type, timestamp, duration_seconds
                    FROM events
                    ORDER BY id DESC
                    LIMIT ?
                    """,
                    (limit,),
                )
                return [_row_to_dict(row) for row in cur.fetchall()]
        except sqlite3.Error:
            logger.exception("get_last_events failed")
            return []

    def get_active_outages(self) -> list[dict[str, Any]]:
        """
        Targets whose *latest* stored event is ``OUTAGE_START`` (no matching end
        recorded yet for that target).
        """
        try:
            with self._conn() as conn:
                cur = conn.execute(
                    """
                    SELECT e.id, e.target, e.event_type, e.timestamp, e.duration_seconds
                    FROM events e
                    INNER JOIN (
                        SELECT target, MAX(id) AS max_id
                        FROM events
                        GROUP BY target
                    ) t ON e.target = t.target AND e.id = t.max_id
                    WHERE e.event_type = 'OUTAGE_START'
                    ORDER BY e.target
                    """
                )
                return [_row_to_dict(row) for row in cur.fetchall()]
        except sqlite3.Error:
            logger.exception("get_active_outages failed")
            return []

    def get_status_snapshot(self, target_names: Sequence[str]) -> list[dict[str, Any]]:
        """
        Latest connectivity per target from ``ping_samples`` (newest row per name).

        ``state`` is ``UP`` or ``DOWN`` from that row. If there are no samples yet,
        returns ``DOWN`` and ``last_change`` null.
        """
        if not target_names:
            return []
        ph = ",".join("?" * len(target_names))
        params = tuple(target_names)
        try:
            with self._conn() as conn:
                cur = conn.execute(
                    f"""
                    SELECT p.target_name, p.ok, p.ts
                    FROM ping_samples p
                    INNER JOIN (
                        SELECT target_name, MAX(id) AS mid
                        FROM ping_samples
                        WHERE target_name IN ({ph})
                        GROUP BY target_name
                    ) t ON p.target_name = t.target_name AND p.id = t.mid
                    """,
                    params,
                )
                by_name = {str(r["target_name"]): (bool(r["ok"]), str(r["ts"])) for r in cur.fetchall()}
        except sqlite3.Error:
            logger.exception("get_status_snapshot failed")
            by_name = {}
        out: list[dict[str, Any]] = []
        for name in target_names:
            if name in by_name:
                ok, ts = by_name[name]
                out.append(
                    {
                        "target": name,
                        "state": "UP" if ok else "DOWN",
                        "last_change": ts,
                    },
                )
            else:
                out.append({"target": name, "state": "DOWN", "last_change": None})
        return out

    def get_recent_events_chronological(self, limit: int) -> list[dict[str, Any]]:
        """The ``limit`` newest rows, ordered oldest → newest (for timelines)."""
        if limit < 1:
            return []
        try:
            with self._conn() as conn:
                cur = conn.execute(
                    """
                    SELECT id, target, event_type, timestamp, duration_seconds
                    FROM (
                        SELECT id, target, event_type, timestamp, duration_seconds
                        FROM events
                        ORDER BY id DESC
                        LIMIT ?
                    ) AS recent
                    ORDER BY id ASC
                    """,
                    (limit,),
                )
                return [_row_to_dict(row) for row in cur.fetchall()]
        except sqlite3.Error:
            logger.exception("get_recent_events_chronological failed")
            return []

    def get_downtime_totals_by_target(self) -> list[dict[str, Any]]:
        """Sum ``duration_seconds`` from completed outages (``OUTAGE_END``) per target."""
        try:
            with self._conn() as conn:
                cur = conn.execute(
                    """
                    SELECT target,
                           COALESCE(SUM(duration_seconds), 0) AS total_seconds
                    FROM events
                    WHERE event_type = 'OUTAGE_END'
                      AND duration_seconds IS NOT NULL
                    GROUP BY target
                    ORDER BY target
                    """
                )
                return [
                    {"target": str(r["target"]), "total_seconds": float(r["total_seconds"])}
                    for r in cur.fetchall()
                ]
        except sqlite3.Error:
            logger.exception("get_downtime_totals_by_target failed")
            return []

    def get_recent_ping_samples(self, limit: int = 5000) -> list[dict[str, Any]]:
        """Recent ping rows (oldest→newest among the last ``limit`` ids) for charts."""
        if limit < 1:
            return []
        try:
            with self._conn() as conn:
                cur = conn.execute(
                    """
                    SELECT id, ts, target_name, ok
                    FROM (
                        SELECT id, ts, target_name, ok
                        FROM ping_samples
                        ORDER BY id DESC
                        LIMIT ?
                    ) t
                    ORDER BY id ASC
                    """,
                    (limit,),
                )
                return [
                    {
                        "id": int(r["id"]),
                        "ts": str(r["ts"]),
                        "target_name": str(r["target_name"]),
                        "ok": int(r["ok"]),
                    }
                    for r in cur.fetchall()
                ]
        except sqlite3.Error:
            logger.exception("get_recent_ping_samples failed")
            return []

    def record(
        self,
        *,
        target_name: str,
        host: str,
        ok: bool,
        latency_ms: float | None,
        detail: str | None = None,
    ) -> None:
        ts = datetime.now(timezone.utc).isoformat()
        try:
            with self._conn() as conn:
                conn.execute(
                    """
                    INSERT INTO ping_samples (ts, target_name, host, ok, latency_ms, detail)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (ts, target_name, host, 1 if ok else 0, latency_ms, detail),
                )
        except sqlite3.Error:
            logger.exception("record failed for target_name=%s", target_name)

    def record_batch(self, rows: Iterable[tuple[str, str, bool, float | None, str | None]]) -> None:
        ts = datetime.now(timezone.utc).isoformat()
        payload = [
            (ts, name, host, 1 if ok else 0, latency_ms, detail)
            for name, host, ok, latency_ms, detail in rows
        ]
        try:
            with self._conn() as conn:
                conn.executemany(
                    """
                    INSERT INTO ping_samples (ts, target_name, host, ok, latency_ms, detail)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    payload,
                )
        except sqlite3.Error:
            logger.exception("record_batch failed (%s rows)", len(payload))


def _row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
    out: dict[str, Any] = {k: row[k] for k in row.keys()}
    if out.get("duration_seconds") is not None:
        out["duration_seconds"] = float(out["duration_seconds"])
    return out
