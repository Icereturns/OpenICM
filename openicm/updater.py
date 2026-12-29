from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List

from openicm.config import BASE_DIR, DATA_DIR

UPDATES_DIR = BASE_DIR / "updates"
UPDATES_DIR.mkdir(parents=True, exist_ok=True)

ALLOWED_DIRS = ("openicm", "scripts")
ALLOWED_FILES = ("requirements.txt", "install.sh", "README.md", "pyproject.toml")


def _find_source_root(staging_dir: Path) -> Path:
    """
    Support copying files directly into updates/ (updates/openicm/...)
    OR copying a single nested folder (updates/Inverter Controller/openicm/...).
    """
    if (staging_dir / "openicm").is_dir():
        return staging_dir
    subdirs = [p for p in staging_dir.iterdir() if p.is_dir() and not p.name.startswith(".")]
    if len(subdirs) == 1 and (subdirs[0] / "openicm").is_dir():
        return subdirs[0]
    return staging_dir


def inspect_staging_dir(staging_dir: Path = UPDATES_DIR) -> Dict[str, Any]:
    staging_dir.mkdir(parents=True, exist_ok=True)
    src_root = _find_source_root(staging_dir)
    found_items: List[str] = []
    for d in ALLOWED_DIRS:
        if (src_root / d).is_dir():
            found_items.append(f"{d}/")
    for f in ALLOWED_FILES:
        if (src_root / f).is_file():
            found_items.append(f)
    return {
        "updates_dir": str(staging_dir),
        "ready": len(found_items) > 0,
        "found_items": found_items,
        "source_root": str(src_root),
    }


def _normalize_shell_scripts(root: Path) -> None:
    """Ensure all .sh and .service files have Unix LF line endings and executable permissions."""
    targets: List[Path] = []
    if (root / "install.sh").is_file():
        targets.append(root / "install.sh")
    scripts_dir = root / "scripts"
    if scripts_dir.is_dir():
        targets.extend(scripts_dir.glob("*.sh"))
        targets.extend(scripts_dir.glob("*.service"))
    for p in targets:
        try:
            p.write_bytes(p.read_bytes().replace(b"\r\n", b"\n"))
            if p.suffix == ".sh":
                os.chmod(str(p), 0o755)
        except Exception:
            pass


def apply_update_from_dir(
    staging_dir: Path = UPDATES_DIR,
    app_dir: Path = BASE_DIR,
    backup_root: Path = DATA_DIR / "update_backups",
    clear_staging: bool = True,
    install_requirements: bool = True,
) -> Dict[str, Any]:
    """
    Safely apply staged OpenICM update files to app_dir.
    NEVER touches data/ (database, settings, backups) or .venv/.
    """
    info = inspect_staging_dir(staging_dir)
    if not info["ready"]:
        raise ValueError(
            f"No update files found in {staging_dir}. Copy 'openicm/' (and optionally 'scripts/', 'requirements.txt') into that folder first."
        )

    src_root = Path(info["source_root"])
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    backup_dir = backup_root / f"backup_{stamp}"
    backup_dir.mkdir(parents=True, exist_ok=True)

    updated: List[str] = []

    # 1. Backup existing allowed dirs/files before replacing
    for d in ALLOWED_DIRS:
        src_d = src_root / d
        dst_d = app_dir / d
        if src_d.is_dir():
            if dst_d.is_dir():
                shutil.copytree(dst_d, backup_dir / d, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
            # Merge/overwrite files safely without deleting unrelated runtime files
            for root_str, _, files in os.walk(src_d):
                rel = Path(root_str).relative_to(src_d)
                if "__pycache__" in rel.parts:
                    continue
                target_sub = dst_d / rel
                target_sub.mkdir(parents=True, exist_ok=True)
                for fn in files:
                    if fn.endswith(".pyc"):
                        continue
                    shutil.copy2(Path(root_str) / fn, target_sub / fn)
            updated.append(f"{d}/")

    req_changed = False
    for f in ALLOWED_FILES:
        src_f = src_root / f
        dst_f = app_dir / f
        if src_f.is_file():
            if dst_f.is_file():
                shutil.copy2(dst_f, backup_dir / f)
            shutil.copy2(src_f, dst_f)
            updated.append(f)
            if f == "requirements.txt":
                req_changed = True

    _normalize_shell_scripts(app_dir)

    # 1b. On Linux/Raspberry Pi, if legacy RunICM watchdog or /etc/xdg/autostart/ICM.desktop is still active,
    # safely back up & disable it (100% revertible via scripts/revert_to_icm.sh!)
    icm_cleanup_note = ""
    if sys.platform.startswith("linux"):
        try:
            xdg_icm = Path("/etc/xdg/autostart/ICM.desktop")
            if xdg_icm.exists():
                xdg_bkp = DATA_DIR / "icm_autostart_backup" / "xdg_autostart"
                xdg_bkp.mkdir(parents=True, exist_ok=True)
                subprocess.run(["sudo", "cp", "-f", str(xdg_icm), str(xdg_bkp / "ICM.desktop")], timeout=10)
                subprocess.run(["sudo", "rm", "-f", str(xdg_icm)], timeout=10)
                icm_cleanup_note = "Disabled /etc/xdg/autostart/ICM.desktop (backed up for Emergency Revert)"
            stop_script = app_dir / "scripts" / "stop_legacy_icm.sh"
            if stop_script.is_file():
                subprocess.run(["bash", str(stop_script)], timeout=15)
        except Exception:
            pass

    # 2. Optionally install updated pip requirements into .venv
    pip_note = ""
    if install_requirements and req_changed:
        venv_pip = app_dir / ".venv" / ("Scripts/pip.exe" if sys.platform.startswith("win") else "bin/pip")
        if venv_pip.is_file():
            proc = subprocess.run(
                [str(venv_pip), "install", "-r", str(app_dir / "requirements.txt")],
                capture_output=True,
                text=True,
                timeout=180,
            )
            pip_note = "pip requirements updated" if proc.returncode == 0 else f"pip warning: {proc.stderr[:200]}"

    # 3. On Linux/Raspberry Pi, ensure USB autosuspend is disabled for existing installations (best-effort)
    if sys.platform.startswith("linux"):
        try:
            usb_cmd = (
                "grep -q 'ATTR{power/control}' /etc/udev/rules.d/99-openicm-usb.rules 2>/dev/null "
                "|| echo 'ACTION==\"add\", SUBSYSTEM==\"usb\", ATTR{power/control}=\"on\"' "
                "| sudo -n tee -a /etc/udev/rules.d/99-openicm-usb.rules >/dev/null 2>&1; "
                "sudo -n udevadm control --reload-rules >/dev/null 2>&1 || true; "
                "for f in /sys/bus/usb/devices/*/power/control; do echo on | sudo -n tee \"$f\" >/dev/null 2>&1 || true; done"
            )
            subprocess.run(["bash", "-c", usb_cmd], timeout=10, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except Exception:
            pass

    # 4. Clear staging folder after successful apply
    if clear_staging:
        for child in staging_dir.iterdir():
            try:
                if child.is_dir():
                    shutil.rmtree(child)
                else:
                    child.unlink()
            except Exception:
                pass

    return {
        "ok": True,
        "updated": updated,
        "backup_dir": str(backup_dir),
        "pip_note": pip_note,
    }


def extract_zip_to_staging(zip_bytes: bytes, staging_dir: Path = UPDATES_DIR) -> Dict[str, Any]:
    """Safely extract an uploaded OpenICM .zip archive into the staging folder (with ZipSlip protection)."""
    staging_dir.mkdir(parents=True, exist_ok=True)
    # Clear old staging files first
    for child in staging_dir.iterdir():
        if child.is_dir():
            shutil.rmtree(child)
        else:
            child.unlink()

    with tempfile.NamedTemporaryFile(delete=False, suffix=".zip") as tmp:
        tmp.write(zip_bytes)
        tmp_path = Path(tmp.name)

    try:
        staging_resolved = staging_dir.resolve()
        with zipfile.ZipFile(tmp_path, "r") as zf:
            for member in zf.infolist():
                # Skip __MACOSX, .venv, data/, .git
                parts = Path(member.filename).parts
                if any(p in (".venv", "data", ".git", "__MACOSX", "__pycache__") for p in parts):
                    continue
                dest = (staging_dir / member.filename).resolve()
                if not str(dest).startswith(str(staging_resolved)):
                    raise ValueError(f"Unsafe zip path: {member.filename}")
                if member.is_dir():
                    dest.mkdir(parents=True, exist_ok=True)
                else:
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    with zf.open(member) as src, open(dest, "wb") as out:
                        shutil.copyfileobj(src, out)
    finally:
        try:
            tmp_path.unlink(missing_ok=True)
        except Exception:
            pass

    return inspect_staging_dir(staging_dir)


def schedule_service_restart() -> bool:
    """
    Trigger a graceful restart of OpenICM on Linux/Raspberry Pi after the HTTP response is sent.
    Uses a delayed clean exit so systemd (Restart=always) restarts the service automatically
    without requiring passwordless sudo, with a fallback systemctl restart.
    """
    if not sys.platform.startswith("linux"):
        return False
    import threading

    def _delayed_exit() -> None:
        import time
        time.sleep(1.5)
        try:
            subprocess.Popen(
                ["bash", "-c", "sudo -n systemctl restart openicm.service 2>/dev/null || true"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except Exception:
            pass
        os._exit(0)

    threading.Thread(target=_delayed_exit, name="openicm-ota-restart", daemon=True).start()
    return True


def parse_semver(version_str: str) -> Tuple[int, ...]:
    """Parse a version/tag string like 'v1.6.0' or '1.5.2' into a comparable int tuple."""
    import re
    nums = [int(x) for x in re.findall(r"\d+", str(version_str or ""))]
    return tuple(nums[:4]) if nums else (0,)


def check_github_release(repo: str, current_version: str, timeout: float = 10.0) -> Dict[str, Any]:
    """
    Query GitHub's public Releases API for the latest release of `repo` (e.g. 'Icereturns/OpenICM').
    Returns update status, changelog snippet, and best downloadable .zip asset URL.
    """
    import httpx

    clean_repo = (repo or "Icereturns/OpenICM").strip().strip("/")
    url = f"https://api.github.com/repos/{clean_repo}/releases/latest"
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": f"OpenICM/{current_version}",
    }
    with httpx.Client(timeout=timeout, follow_redirects=True) as client:
        resp = client.get(url, headers=headers)
        if resp.status_code == 404:
            return {
                "ok": False,
                "repo": clean_repo,
                "current_version": current_version,
                "update_available": False,
                "error": f"No published GitHub releases found for {clean_repo}",
            }
        resp.raise_for_status()
        data = resp.json()

    tag_name = str(data.get("tag_name") or "").strip()
    latest_ver = tag_name.lstrip("vV")
    update_available = parse_semver(latest_ver) > parse_semver(current_version)

    # Prefer attached OpenICM-*-Release.zip (or any .zip asset), fallback to GitHub source zipball
    download_url = ""
    asset_name = ""
    for asset in data.get("assets") or []:
        aname = str(asset.get("name") or "")
        if aname.lower().endswith(".zip") and "pi-" not in aname.lower():
            download_url = str(asset.get("browser_download_url") or "")
            asset_name = aname
            break
    if not download_url:
        download_url = str(data.get("zipball_url") or "")
        asset_name = f"{clean_repo.split('/')[-1]}-{tag_name}.zip"

    return {
        "ok": True,
        "repo": clean_repo,
        "current_version": current_version,
        "latest_version": latest_ver,
        "tag_name": tag_name,
        "release_name": str(data.get("name") or tag_name),
        "published_at": str(data.get("published_at") or ""),
        "release_notes": str(data.get("body") or "")[:1500],
        "html_url": str(data.get("html_url") or f"https://github.com/{clean_repo}/releases"),
        "download_url": download_url,
        "asset_name": asset_name,
        "update_available": update_available,
    }


def download_github_release_zip(download_url: str, current_version: str, timeout: float = 60.0) -> bytes:
    """Download a GitHub release .zip archive into memory (capped at 50 MB for safety)."""
    import httpx

    if not download_url or not download_url.startswith("https://"):
        raise ValueError("Invalid GitHub release download URL")
    headers = {"User-Agent": f"OpenICM/{current_version}"}
    with httpx.Client(timeout=timeout, follow_redirects=True) as client:
        resp = client.get(download_url, headers=headers)
        resp.raise_for_status()
        if len(resp.content) > 50 * 1024 * 1024:
            raise ValueError("Downloaded release archive exceeds 50 MB safety limit")
        return resp.content
