#!/usr/bin/env bash
# setup_cron.sh - schedule monitor.py with cron.
#
#   ./setup_cron.sh install            run every 5 minutes (default)
#   INTERVAL=1 ./setup_cron.sh install run every minute
#   ./setup_cron.sh install --dry-run  show the cron line without installing it
#   ./setup_cron.sh status             show whether it is installed
#   ./setup_cron.sh remove             uninstall it
#
# Only the line tagged "# linux-system-monitor" is ever touched; the rest of
# your crontab is left alone.

set -euo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TAG="# linux-system-monitor"
INTERVAL="${INTERVAL:-5}"
ACTION="${1:-status}"
DRY_RUN="${2:-}"

if ! [[ "$INTERVAL" =~ ^[0-9]+$ ]] || (( INTERVAL < 1 || INTERVAL > 59 )); then
  echo "INTERVAL must be a whole number of minutes between 1 and 59." >&2
  exit 1
fi

PYTHON="$(command -v python3 || true)"
if [[ -z "$PYTHON" ]]; then
  echo "python3 not found." >&2
  exit 1
fi

CRON_LINE="*/${INTERVAL} * * * * cd \"${DIR}\" && \"${PYTHON}\" monitor.py once >> logs/cron.log 2>&1 ${TAG}"

current_crontab() { crontab -l 2>/dev/null || true; }
without_ours()    { current_crontab | grep -vF "$TAG" || true; }

case "$ACTION" in
  install)
    if [[ "$DRY_RUN" == "--dry-run" ]]; then
      echo "Would add this line to your crontab:"
      printf '%s\n' "$CRON_LINE"
      exit 0
    fi
    command -v crontab >/dev/null || { echo "crontab is not installed (try: sudo apt install cron)." >&2; exit 1; }
    mkdir -p "$DIR/logs"
    # Build the complete new crontab in a variable first, then install it in one
    # step, so we never read and overwrite the crontab at the same time.
    NEW_TAB="$(without_ours)"
    NEW_TAB="${NEW_TAB:+$NEW_TAB$'\n'}$CRON_LINE"
    printf '%s\n' "$NEW_TAB" | crontab -
    echo "Installed: monitor runs every ${INTERVAL} minute(s). Logs: $DIR/logs/"
    ;;
  remove)
    command -v crontab >/dev/null || { echo "crontab is not installed." >&2; exit 1; }
    NEW_TAB="$(without_ours)"
    if [[ -n "$NEW_TAB" ]]; then
      printf '%s\n' "$NEW_TAB" | crontab -
    else
      crontab -r 2>/dev/null || true   # nothing else left: remove the empty crontab
    fi
    echo "Removed the monitor entry from your crontab."
    ;;
  status)
    if command -v crontab >/dev/null && current_crontab | grep -qF "$TAG"; then
      echo "Installed:"
      current_crontab | grep -F "$TAG"
    else
      echo "Not installed."
    fi
    ;;
  *)
    echo "Usage: $0 {install [--dry-run]|remove|status}" >&2
    exit 1
    ;;
esac
