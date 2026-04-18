"""Central configuration for netwatch.

Edit ``TARGETS`` and ``POLL_INTERVAL`` here. To add a host, append another dict
to ``TARGETS``. Optional per-row keys (for future use) are supported via
``get_target_field`` / ``_row_to_target`` — e.g. ``{"enabled": False}`` to keep
a row in the list but skip probing when building :class:`Target` with
``enabled=False``.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping

__all__ = [
    "POLL_INTERVAL",
    "TARGETS",
    "Target",
    "Settings",
    "get_target_field",
    "targets_from_config",
]

# ---------------------------------------------------------------------------
# Primary knobs — extend by adding dicts to TARGETS or new constants below.
# ---------------------------------------------------------------------------

POLL_INTERVAL: int | float = 2  # seconds between probe rounds

TARGETS: list[dict[str, Any]] = [
    {"name": "router", "ip": "192.168.1.1"},
    {"name": "internet", "ip": "8.8.8.8"},
    {"name": "dns", "ip": "1.1.1.1"},
    {"name": "telecom1", "ip": "195.222.32.10"},
    {"name": "telecom2", "ip": "195.222.32.20"},
    # FQDN u "ip": ping prvo radi DNS lookup pa ICMP — ako IP pingovi rade, a ovo ne, često je kvar DNS-a.
    {"name": "dns_google", "ip": "google.com"},
    {"name": "dns_cool", "ip": "biro-cool.com"},
]


def get_target_field(row: Mapping[str, Any], key: str, default: Any = None) -> Any:
    """Read a field from a target row; use when you add custom keys to TARGETS."""
    return row.get(key, default)


@dataclass(frozen=True)
class Target:
    """Normalized probe destination (``ip`` from config is stored as ``host``)."""

    name: str
    host: str
    enabled: bool = True


def _row_to_target(row: Mapping[str, Any]) -> Target:
    name = str(row["name"])
    host = str(row["ip"])
    enabled = bool(get_target_field(row, "enabled", True))
    return Target(name=name, host=host, enabled=enabled)


def targets_from_config() -> tuple[Target, ...]:
    """Build immutable targets from ``TARGETS`` (call after editing the list)."""
    log = logging.getLogger(__name__)
    out: list[Target] = []
    for i, row in enumerate(TARGETS):
        try:
            out.append(_row_to_target(row))
        except Exception:
            log.exception("Invalid TARGETS[%s], skipping entry: %r", i, row)
    return tuple(out)


def _default_db_path() -> Path:
    raw = (os.environ.get("NETWATCH_DATA_DIR") or "").strip()
    if raw:
        base = Path(raw).expanduser()
        if base.is_dir():
            return base / "netwatch.db"
    return Path(__file__).resolve().parent / "netwatch.db"


@dataclass
class Settings:
    """Runtime settings; interval and targets default from this module + env."""

    interval_seconds: float = field(default_factory=lambda: float(POLL_INTERVAL))
    db_path: Path = field(default_factory=_default_db_path)
    targets: tuple[Target, ...] = field(default_factory=targets_from_config)

    @classmethod
    def from_env(cls) -> Settings:
        log = logging.getLogger(__name__)
        s = cls()
        s.targets = targets_from_config()
        if v := os.environ.get("NETWATCH_INTERVAL"):
            try:
                s.interval_seconds = max(0.5, float(v))
            except (TypeError, ValueError):
                log.warning("Invalid NETWATCH_INTERVAL=%r, using default", v)
        if v := os.environ.get("NETWATCH_DB"):
            try:
                s.db_path = Path(v).expanduser()
            except OSError:
                log.warning("Invalid NETWATCH_DB=%r, using default", v)
        if os.environ.get("NETWATCH_NO_OPTIONAL_DNS", "").lower() in ("1", "true", "yes"):
            try:
                s = _with_targets_disabled(s, "dns")
            except Exception:
                log.exception("Failed to apply NETWATCH_NO_OPTIONAL_DNS")
        return s


def _with_targets_disabled(settings: Settings, name: str) -> Settings:
    targets = tuple(
        Target(t.name, t.host, False) if t.name == name else t for t in settings.targets
    )
    return Settings(
        interval_seconds=settings.interval_seconds,
        db_path=settings.db_path,
        targets=targets,
    )
