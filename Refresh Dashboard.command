#!/bin/zsh
# Double-click to refresh the dashboard data.
#
# 1. downloads the newest daily snapshots from GitHub (no YouTube quota used)
# 2. rebuilds the warehouse and runs the 13 validation checks
# 3. if every check passes, rewrites exports/ (the files Tableau reads)
# 4. opens the dashboard, or, if Tableau is already open, tells you to press F5
#
# Tip: drag this file to the right side of your Dock to use it as a button.
# Same as running in Terminal:  python warehouse/build.py --pull

cd "${0:A:h}" || exit 1
WORKBOOK="tableau/disney_youtube_starter.twb"

notify() { osascript -e "display notification \"$2\" with title \"$1\"" >/dev/null 2>&1; }

echo "Refreshing Disney YouTube dashboard data..."
echo
source .venv/bin/activate || { echo "Missing .venv. See README setup."; read "?Press Return to close"; exit 1; }
python warehouse/build.py --pull
build_status=$?
echo

if [[ $build_status -ne 0 ]]; then
  notify "Dashboard refresh FAILED" "A check failed or the download broke. Tableau still shows the last good data."
  echo "Refresh failed (see the messages above). Tableau still shows the last good data."
elif [[ "$1" == "--no-open" ]]; then
  echo "Refreshed."
elif pgrep -f "MacOS/Tableau" >/dev/null; then
  notify "Dashboard data refreshed" "Tableau is open: press F5 (or reopen the workbook) to see it."
  echo "Refreshed. Tableau is already open: press F5 there to load the new data."
else
  notify "Dashboard data refreshed" "Opening the dashboard..."
  echo "Refreshed. Opening the dashboard..."
  open "$WORKBOOK"
fi

[[ "$1" == "--no-open" ]] || read "?Press Return to close this window"
exit $build_status
