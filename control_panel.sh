#!/usr/bin/env bash
# Friendly One-Click Control Panel for Raspberry Pi Desktop (uses GUI dialogs if zenity is installed)
set -euo pipefail

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

if command -v zenity >/dev/null 2>&1 && [ -n "${DISPLAY:-}" ]; then
  CHOICE=$(zenity --list --title="OpenICM Control Panel" \
    --text="Choose an action:" \
    --width=520 --height=320 \
    --column="Action" --column="Description" \
    "OPEN"    "Open OpenICM Web Dashboard in Browser" \
    "MIGRATE" "Migrate from Legacy ICM -> OpenICM (Auto-Start + Import DB)" \
    "REVERT"  "EMERGENCY REVERT: Stop OpenICM & Restore Legacy ICM" \
    "STATUS"  "View OpenICM Service Status" || true)

  case "$CHOICE" in
    OPEN)
      xdg-open "http://127.0.0.1:8080" >/dev/null 2>&1 &
      ;;
    MIGRATE)
      if zenity --question --title="Confirm Migration" --text="This will stop legacy ICM, back up its autostart settings, import your ICMSolar.db history, and enable OpenICM on startup.\n\nYour original ICM folder will NOT be modified.\n\nProceed?"; then
        OUT="$("$APP_DIR/scripts/migrate_from_icm.sh" 2>&1 || true)"
        zenity --info --title="Migration Result" --width=540 --text="$OUT"
      fi
      ;;
    REVERT)
      if zenity --question --title="EMERGENCY REVERT" --text="This will stop OpenICM, remove OpenICM from startup, and restore legacy ICM to startup.\n\nProceed?"; then
        OUT="$("$APP_DIR/scripts/revert_to_icm.sh" 2>&1 || true)"
        zenity --info --title="Revert Complete" --width=540 --text="$OUT"
      fi
      ;;
    STATUS)
      ST="$(systemctl status openicm.service --no-pager -n 15 2>&1 || true)"
      zenity --text-info --title="OpenICM Service Status" --width=640 --height=420 <<< "$ST"
      ;;
  esac
else
  echo "=========================================="
  echo "         OpenICM Control Panel"
  echo "=========================================="
  echo "  1) Migrate from Legacy ICM -> OpenICM"
  echo "  2) EMERGENCY REVERT: Restore Legacy ICM"
  echo "  3) Check OpenICM Service Status"
  echo "  4) Exit"
  read -rp "Select [1-4]: " ans
  case "$ans" in
    1) "$APP_DIR/scripts/migrate_from_icm.sh" ;;
    2) "$APP_DIR/scripts/revert_to_icm.sh" ;;
    3) systemctl status openicm.service --no-pager -n 20 || true ;;
    *) exit 0 ;;
  esac
  read -rp "Press Enter to close..." _
fi
