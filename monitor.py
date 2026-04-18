"""ICMP reachability via system ping (Linux-first, Windows optional).

Designed for long-running use: bounded subprocess timeouts, one packet per
invocation (-c 1 / -n 1), optional single retry only after a hard timeout.
"""

from __future__ import annotations

import logging
import platform
import re
import subprocess
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Sequence, TypedDict

EventSink = Callable[[dict[str, Any]], None] | None

from config import Target

logger = logging.getLogger(__name__)

# Consecutive probe counts before declaring outage / recovery (see OutageDetector).
OUTAGE_FAIL_THRESHOLD: int = 3
OUTAGE_RECOVER_THRESHOLD: int = 3

# Cadence owned by caller (e.g. main.py); exported for a single source of truth.
INTERVAL_SECONDS: float = 2.0

# Wire wait is 1s (-W / -w); cap subprocess slightly above so iputils can exit cleanly.
WIRE_WAIT_SEC: float = 1.0
PING_SUBPROCESS_TIMEOUT_SEC: float = 1.05

# Single-ping retries on failure (still -c1 each; small delay avoids CPU hammering).
PING_MAX_ATTEMPTS: int = 3
PING_RETRY_DELAY_SEC: float = 0.2

_RE_TIME_LINUX = re.compile(r"time=([\d.]+)\s*ms", re.IGNORECASE)
_RE_TIME_WIN_LT1 = re.compile(r"time\s*<\s*1\s*ms", re.IGNORECASE)
_RE_TIME_WIN = re.compile(r"time=(\d+)\s*ms", re.IGNORECASE)
_RE_TIME_WIN_LOOSE = re.compile(r"(\d+)\s*ms\s*TTL=", re.IGNORECASE)


class ProbeDict(TypedDict, total=False):
    """One measurement row (wire / log friendly)."""

    timestamp: str
    target: str
    ip: str
    success: bool
    latency_ms: float
    detail: str


def _utc_timestamp() -> str:
    return datetime.now(timezone.utc).isoformat()


def _ping_cmd(host: str) -> list[str]:
    system = platform.system().lower()
    if system == "windows":
        return ["ping", "-n", "1", "-w", str(int(WIRE_WAIT_SEC * 1000)), host]
    # iputils ping (Ubuntu): -c 1 one packet, -W deadline for reply (seconds)
    return ["ping", "-c", "1", "-W", str(WIRE_WAIT_SEC), host]


def _parse_latency_ms(output: str) -> float | None:
    m = _RE_TIME_LINUX.search(output)
    if m:
        return float(m.group(1))
    if _RE_TIME_WIN_LT1.search(output):
        return 0.5
    m = _RE_TIME_WIN.search(output)
    if m:
        return float(m.group(1))
    m = _RE_TIME_WIN_LOOSE.search(output)
    if m:
        return float(m.group(1))
    return None


def _run_ping_once(host: str) -> tuple[bool, float | None, str | None]:
    """Exactly one system ping invocation (-c1 / -n1)."""
    cmd = _ping_cmd(host)
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=PING_SUBPROCESS_TIMEOUT_SEC,
        )
    except subprocess.TimeoutExpired:
        return False, None, "timeout"
    except OSError as exc:
        logger.warning("ping failed to start for %s: %s", host, exc)
        return False, None, str(exc)

    out = (proc.stdout or "") + (proc.stderr or "")
    latency = _parse_latency_ms(out)
    if proc.returncode == 0:
        return True, latency, None
    tail = (out.strip().splitlines()[-1] if out.strip() else None) or f"exit {proc.returncode}"
    return False, latency, tail[:500]


def _ping_host_resilient(host: str) -> tuple[bool, float | None, str | None]:
    """
    Up to ``PING_MAX_ATTEMPTS`` single-ping tries (-c1 / -n1) per host per cycle,
    with a short pause between attempts on failure (transient loss / timeout).
    """
    last: tuple[bool, float | None, str | None] = (False, None, "no_attempt")
    for attempt in range(PING_MAX_ATTEMPTS):
        try:
            ok, latency, detail = _run_ping_once(host)
        except Exception as exc:
            logger.exception("unexpected error during ping to %s", host)
            ok, latency, detail = False, None, str(exc)[:500]
        last = (ok, latency, detail)
        if ok:
            return ok, latency, detail
        if attempt + 1 < PING_MAX_ATTEMPTS:
            time.sleep(PING_RETRY_DELAY_SEC)
    return last


def probe_target(target: Target) -> ProbeDict:
    """Run one probe cycle for a single enabled target (see `probe_round`)."""
    if not target.enabled:
        raise ValueError("target is disabled")
    try:
        ok, latency_ms, detail = _ping_host_resilient(target.host)
    except Exception as exc:
        logger.exception("probe_target failed for %s", target.name)
        ok, latency_ms, detail = False, None, str(exc)[:500]
    row: ProbeDict = {
        "timestamp": _utc_timestamp(),
        "target": target.name,
        "ip": target.host,
        "success": ok,
    }
    if latency_ms is not None:
        row["latency_ms"] = round(latency_ms, 3)
    if detail:
        row["detail"] = detail
    return row


def probe_round(targets: Sequence[Target]) -> list[ProbeDict]:
    """Probe each enabled target once (bounded retries per target)."""
    out: list[ProbeDict] = []
    for t in targets:
        if not t.enabled:
            continue
        out.append(probe_target(t))
    return out


# Backwards-compatible name used by main.py
def probe_targets(targets: Sequence[Target]) -> list[ProbeDict]:
    return probe_round(targets)


@dataclass
class _OutageState:
    fail_streak: int = 0
    success_streak: int = 0
    in_outage: bool = False
    outage_started_at: datetime | None = None


class OutageDetector:
    """
    Stateful outage / recovery detection. Emits application logs only on
    ``outage_start`` (after N consecutive failures) and ``outage_end`` (after N
    consecutive successes while in outage). Individual pings are not logged.
    """

    def __init__(
        self,
        *,
        fail_threshold: int = OUTAGE_FAIL_THRESHOLD,
        recover_threshold: int = OUTAGE_RECOVER_THRESHOLD,
        event_sink: EventSink = None,
    ) -> None:
        self._fail_threshold = max(1, fail_threshold)
        self._recover_threshold = max(1, recover_threshold)
        self._by_target: dict[str, _OutageState] = {}
        self._event_sink = event_sink

    def feed_round(self, probes: Sequence[ProbeDict]) -> None:
        for row in probes:
            try:
                self.feed(row)
            except Exception:
                logger.exception("feed_round failed for probe %r", row.get("target"))

    def feed(self, probe: ProbeDict) -> None:
        name = str(probe.get("target", ""))
        if not name:
            logger.warning("outage feed skipped (empty target)")
            return
        try:
            ts = _parse_probe_timestamp(str(probe.get("timestamp", "")))
        except (TypeError, ValueError) as exc:
            logger.warning("outage feed skipped (bad timestamp) target=%r: %s", name, exc)
            return
        st = self._by_target.setdefault(name, _OutageState())
        ts_raw = str(probe.get("timestamp", ""))

        if probe.get("success") is True:
            st.fail_streak = 0
            if st.in_outage:
                st.success_streak += 1
                if st.success_streak >= self._recover_threshold:
                    end_ts = ts
                    duration_sec: float | None = None
                    if st.outage_started_at is not None:
                        duration_sec = (end_ts - st.outage_started_at).total_seconds()
                    st.in_outage = False
                    st.success_streak = 0
                    st.outage_started_at = None
                    end_payload: dict[str, Any] = {
                        "target": name,
                        "event_type": "OUTAGE_END",
                        "timestamp": ts_raw,
                    }
                    if duration_sec is not None:
                        end_payload["duration_seconds"] = duration_sec
                    if self._event_sink:
                        try:
                            self._event_sink(end_payload)
                        except Exception:
                            logger.exception("event_sink failed for OUTAGE_END %s", name)
                    if duration_sec is not None:
                        logger.info(
                            "outage_end target=%s timestamp=%s duration_sec=%.3f",
                            name,
                            ts_raw,
                            duration_sec,
                        )
                    else:
                        logger.info(
                            "outage_end target=%s timestamp=%s duration_sec=n/a",
                            name,
                            ts_raw,
                        )
            else:
                st.success_streak = 0
            return

        st.success_streak = 0
        if st.in_outage:
            return

        st.fail_streak += 1
        if st.fail_streak >= self._fail_threshold:
            st.in_outage = True
            st.fail_streak = 0
            st.outage_started_at = ts
            start_payload = {
                "target": name,
                "event_type": "OUTAGE_START",
                "timestamp": ts_raw,
            }
            if self._event_sink:
                try:
                    self._event_sink(start_payload)
                except Exception:
                    logger.exception("event_sink failed for OUTAGE_START %s", name)
            logger.warning(
                "outage_start target=%s timestamp=%s",
                name,
                ts_raw,
            )


def _parse_probe_timestamp(iso: str) -> datetime:
    """Parse ISO timestamps produced by :func:`_utc_timestamp`."""
    if iso.endswith("Z"):
        iso = iso[:-1] + "+00:00"
    return datetime.fromisoformat(iso)
