from __future__ import annotations

import os
from pathlib import Path

from openicm.database import Database
from openicm.importer import import_icm_database, import_icm_schedule_inis


def test_import_legacy_ini_into_48_slots(tmp_path):
    db = Database(tmp_path / "migrated.db")
    grid_ini = tmp_path / "GridTimes.ini"
    ac_ini = tmp_path / "ACChargeSettings.ini"
    grid_ini.write_text(
        "[Time Setup]\n" + "\n".join(f"Hours{h}={'0' if h < 6 else '2'}" for h in range(24)),
        encoding="utf-8",
    )
    ac_ini.write_text(
        "[Time Setup]\n" + "\n".join(f"Hours{h}={'1' if h < 6 else ''}" for h in range(24)),
        encoding="utf-8",
    )
    count = import_icm_schedule_inis(db, grid_ini, ac_ini)
    assert count == 48
    slots = db.get_schedule()
    assert slots[0]["output_mode"] == "GRID"
    assert slots[12]["output_mode"] == "SBU"

    legacy_dir = os.environ.get("OPENICM_TEST_LEGACY_DIR")
    if legacy_dir:
        legacy_db = Path(legacy_dir) / "ICMSolar.db"
        if legacy_db.exists():
            stats = import_icm_database(legacy_db, db)
            assert stats["daily_rows"] > 0
