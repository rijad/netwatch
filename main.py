#!/usr/bin/env python3
"""netwatch — periodic connectivity checks, outage detection, SQLite persistence.

Intended for 24/7 use: each cycle builds short-lived probe rows only (bounded by
the number of targets); Storage uses a new SQLite connection per operation, so
nothing accumulates across iterations.

Logging: rotating ``netwatch.log`` next to the DB (or ``NETWATCH_LOG`` path). Probe
cycle exceptions are logged and the loop continues with bounded backoff.
"""

from __future__ import annotations

import argparse
import logging
import signal
import threading
import time
from pathlib import Path
from typing import Any

from config import Settings, Target
from email_notify import load_email_config, send_digest, send_outage_notification
from logging_setup import default_log_path, setup_logging
from monitor import OutageDetector, probe_targets
from storage import Storage

logger = logging.getLogger("netwatch")

# After repeated cycle failures, add bounded extra sleep (no busy-loop).
_BACKOFF_CAP_SEC = 30.0
_BACKOFF_BASE_SEC = 0.35


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description="Monitor targets from config, probe every interval, record pings and outage events.",
    )
    p.add_argument(
        "--interval",
        type=float,
        default=None,
        help="Seconds between probe rounds (default: config Settings.interval_seconds, typically 2)",
    )
    p.add_argument("--db", type=Path, default=None, help="SQLite database path (overrides config / env)")
    p.add_argument(
        "--no-optional-dns",
        action="store_true",
        help="Disable the optional dns target (1.1.1.1) from config",
    )
    p.add_argument("--verbose", "-v", action="store_true", help="DEBUG logging")
    p.add_argument(
        "--no-email",
        action="store_true",
        help="Ne šalji SMTP poruke čak i ako je NETWATCH_SMTP_HOST postavljen",
    )
    return p.parse_args(argv)


def _apply_cli(settings: Settings, args: argparse.Namespace) -> Settings:
    interval = args.interval if args.interval is not None else settings.interval_seconds
    db_path = args.db.expanduser() if args.db else settings.db_path
    targets = settings.targets
    if args.no_optional_dns:
        targets = tuple(
            Target(t.name, t.host, False) if t.name == "dns" else t for t in targets
        )
    return Settings(interval_seconds=max(0.5, float(interval)), db_path=db_path, targets=targets)


def _enabled_targets(targets: tuple[Target, ...]) -> tuple[Target, ...]:
    return tuple(t for t in targets if t.enabled)


def _run_probe_cycle(
    *,
    targets: tuple[Target, ...],
    outages: OutageDetector,
    storage: Storage,
) -> None:
    """One round: ping → outage state → SQLite (samples + events via detector sink)."""
    probes = probe_targets(targets)
    outages.feed_round(probes)
    if not probes:
        return
    storage.record_batch(
        [
            (
                row["target"],
                row["ip"],
                row["success"],
                row.get("latency_ms"),
                row.get("detail"),
            )
            for row in probes
        ],
    )


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    settings = _apply_cli(Settings.from_env(), args)
    setup_logging(log_path=default_log_path(settings.db_path), verbose=args.verbose, console=True)

    targets = _enabled_targets(settings.targets)
    if not targets:
        logger.error("No enabled targets in config; nothing to monitor.")
        logging.shutdown()
        return 1

    storage = Storage(settings.db_path)

    email_cfg = None if args.no_email else load_email_config()
    if email_cfg:
        logger.info(
            "SMTP obavijesti uključene (outage=%s, digest_h=%s, primatelji=%s)",
            email_cfg.notify_outage,
            email_cfg.digest_hours or "isključeno",
            len(email_cfg.recipients),
        )

    def _save_outage_event(event: dict[str, Any]) -> None:
        try:
            storage.save_event(event)
        except Exception:
            logger.exception("save_event failed for %r", event.get("target"))
            return
        if email_cfg:
            try:
                send_outage_notification(email_cfg, event)
            except Exception:
                logger.exception("email outage failed for %r", event.get("target"))

    outages = OutageDetector(event_sink=_save_outage_event)

    stop = threading.Event()

    def _handle_stop(_signum: int, _frame: object | None) -> None:
        stop.set()

    signal.signal(signal.SIGINT, _handle_stop)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, _handle_stop)

    interval = settings.interval_seconds
    consecutive_errors = 0
    last_digest_mono = 0.0

    logger.info(
        "netwatch started: interval=%ss db=%s log=%s targets=%s",
        interval,
        settings.db_path,
        default_log_path(settings.db_path),
        ", ".join(f"{t.name}({t.host})" for t in targets),
    )

    try:
        while not stop.is_set():
            round_started = time.monotonic()
            extra_sleep = 0.0
            try:
                _run_probe_cycle(targets=targets, outages=outages, storage=storage)
                consecutive_errors = 0
            except Exception:
                logger.exception("probe cycle failed; will backoff and continue")
                consecutive_errors = min(consecutive_errors + 1, 16)
                extra_sleep = min(
                    _BACKOFF_CAP_SEC,
                    _BACKOFF_BASE_SEC * (2 ** (consecutive_errors - 1)),
                )

            if email_cfg and email_cfg.digest_hours > 0:
                now_m = time.monotonic()
                if last_digest_mono <= 0.0:
                    last_digest_mono = now_m
                elif (now_m - last_digest_mono) >= email_cfg.digest_hours * 3600.0:
                    try:
                        send_digest(email_cfg, storage, [t.name for t in targets])
                        last_digest_mono = now_m
                    except Exception:
                        logger.exception("email digest failed")

            elapsed = time.monotonic() - round_started
            sleep_for = max(0.0, interval - elapsed) + extra_sleep
            if sleep_for > 0.0:
                stop.wait(timeout=sleep_for)
    finally:
        logger.info("Stopped cleanly.")
        logging.shutdown()

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
