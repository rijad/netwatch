#!/usr/bin/env python3
"""Obriši cijelu povijest u netwatch SQLite bazi (ping_samples + events).

Zaustavi agenta (`main.py`) prije resetiranja da nema zaključane datoteke.

Primjeri::

    python reset_db.py              # traži potvrdu [y/N]
    python reset_db.py --yes      # bez pitanja
    python reset_db.py --db C:\\putanja\\druga.db --yes
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
from pathlib import Path

from config import Settings


def reset_database(db_path: Path, *, skip_confirm: bool) -> int:
    db_path = db_path.expanduser().resolve()
    if not db_path.is_file():
        print(f"Nema baze: {db_path}", file=sys.stderr)
        return 1

    if not skip_confirm:
        try:
            ans = input(f"Obrisati SVE zapise u {db_path}? [y/N] ")
        except EOFError:
            print("Nema TTY-a; koristi --yes", file=sys.stderr)
            return 1
        if ans.strip().lower() not in ("y", "yes", "d", "da"):
            print("Odustanak.")
            return 1

    try:
        conn = sqlite3.connect(db_path, timeout=30.0)
    except sqlite3.Error as exc:
        print(f"Ne mogu otvoriti bazu: {exc}", file=sys.stderr)
        return 1

    try:
        conn.execute("DELETE FROM ping_samples")
        conn.execute("DELETE FROM events")
        conn.commit()
        try:
            conn.execute("VACUUM")
            conn.commit()
        except sqlite3.Error as exc:
            print(f"Upozorenje: VACUUM nije uspio (možda je baza još otvorena): {exc}", file=sys.stderr)
    finally:
        conn.close()

    print(f"Gotovo. Povijest obrisana: {db_path}")
    return 0


def main() -> int:
    p = argparse.ArgumentParser(description="Reset netwatch SQLite (cijela historija pingova i outagea).")
    p.add_argument(
        "--yes",
        "-y",
        action="store_true",
        help="Bez interaktivne potvrde (za skripte / CI)",
    )
    p.add_argument(
        "--db",
        type=Path,
        default=None,
        help="Putanja do .db (inače iz Settings / NETWATCH_DB)",
    )
    args = p.parse_args()
    settings = Settings.from_env()
    db_path = args.db if args.db is not None else settings.db_path
    return reset_database(db_path, skip_confirm=args.yes)


if __name__ == "__main__":
    raise SystemExit(main())
