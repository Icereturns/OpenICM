#!/usr/bin/env python3
"""CLI helper to migrate legacy ICMSolar.db and .ini schedules into OpenICM."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from openicm.database import Database
from openicm.importer import import_icm_database, import_icm_schedule_inis


def main() -> None:
    parser = argparse.ArgumentParser(description="Import legacy ICM data into OpenICM")
    parser.add_argument("--db", type=Path, help="Path to legacy ICMSolar.db")
    parser.add_argument("--wipe", action="store_true", help="Wipe existing history tables before importing (removes any simulator/test data)")
    parser.add_argument("--grid-ini", type=Path, help="Path to GridTimes.ini")
    parser.add_argument("--ac-ini", type=Path, help="Path to ACChargeSettings.ini")
    parser.add_argument("--target", type=Path, default=None, help="Target OpenICM SQLite DB path")
    args = parser.parse_args()

    db = Database(args.target)
    if args.db:
        stats = import_icm_database(args.db, db, wipe_existing=args.wipe)
        print(f"Imported ICMSolar.db: {stats}")
    if args.grid_ini or args.ac_ini:
        slots = import_icm_schedule_inis(db, args.grid_ini, args.ac_ini)
        print(f"Imported {slots} half-hour schedule slots from .ini files")


if __name__ == "__main__":
    main()
