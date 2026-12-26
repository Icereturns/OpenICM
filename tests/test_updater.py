from __future__ import annotations

import io
import zipfile
from pathlib import Path

from openicm.updater import apply_update_from_dir, extract_zip_to_staging, inspect_staging_dir


def test_folder_update_preserves_data_and_normalizes_lf(tmp_path: Path):
    app_dir = tmp_path / "app"
    staging = tmp_path / "updates"
    backups = tmp_path / "backups"

    # Existing app with user DB in data/
    (app_dir / "openicm").mkdir(parents=True)
    (app_dir / "openicm" / "__init__.py").write_text('__version__ = "1.0.0"\n')
    (app_dir / "data").mkdir(parents=True)
    (app_dir / "data" / "openicm.db").write_text("USER_REAL_DATA")

    # Stage an update (nested folder + Windows CRLF in a .sh script)
    (staging / "Inverter Controller" / "openicm").mkdir(parents=True)
    (staging / "Inverter Controller" / "openicm" / "__init__.py").write_text('__version__ = "1.1.0"\n')
    (staging / "Inverter Controller" / "scripts").mkdir(parents=True)
    (staging / "Inverter Controller" / "scripts" / "test.sh").write_bytes(b"#!/usr/bin/env bash\r\necho hi\r\n")
    # Even if someone accidentally put data/ in updates, updater must NEVER overwrite real data/
    (staging / "Inverter Controller" / "data").mkdir(parents=True)
    (staging / "Inverter Controller" / "data" / "openicm.db").write_text("FAKE_DATA")

    info = inspect_staging_dir(staging)
    assert info["ready"] is True
    assert "openicm/" in info["found_items"]

    res = apply_update_from_dir(
        staging_dir=staging,
        app_dir=app_dir,
        backup_root=backups,
        clear_staging=True,
        install_requirements=False,
    )
    assert res["ok"] is True
    assert '__version__ = "1.1.0"' in (app_dir / "openicm" / "__init__.py").read_text()
    # User DB untouched!
    assert (app_dir / "data" / "openicm.db").read_text() == "USER_REAL_DATA"
    # Shell script converted to LF!
    assert b"\r\n" not in (app_dir / "scripts" / "test.sh").read_bytes()
    # Backup created!
    assert (Path(res["backup_dir"]) / "openicm" / "__init__.py").exists()
    # Staging cleared!
    assert list(staging.iterdir()) == []


def test_zip_extract_skips_data_and_venv(tmp_path: Path):
    staging = tmp_path / "updates"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("OpenICM/openicm/__init__.py", '__version__ = "1.2.0"\n')
        zf.writestr("OpenICM/data/openicm.db", "SHOULD_BE_SKIPPED")
        zf.writestr("OpenICM/.venv/bin/python", "SHOULD_BE_SKIPPED")

    info = extract_zip_to_staging(buf.getvalue(), staging_dir=staging)
    assert info["ready"] is True
    assert not (staging / "OpenICM" / "data").exists()
    assert not (staging / "OpenICM" / ".venv").exists()
