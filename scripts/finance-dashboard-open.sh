#!/bin/sh
# Open the local finance dashboard: start the server if it is not already
# up, then point the browser at it. Safe to run repeatedly.
set -eu

REPO="$(cd "$(dirname "$0")/.." && pwd)"
PORT=8765
URL="http://127.0.0.1:$PORT"
LOG="$HOME/Library/Logs/finance-dashboard.log"

running() {
	/usr/bin/curl -sS -o /dev/null --max-time 2 "$URL/" 2>/dev/null
}

if running; then
	echo "finance-dashboard: already running on $URL"
else
	echo "finance-dashboard: starting server, logging to $LOG"
	mkdir -p "$(dirname "$LOG")"
	nohup /usr/bin/python3 "$REPO/dashboard/server.py" --stack-finance "$REPO" >>"$LOG" 2>&1 &
	i=0
	while [ "$i" -lt 30 ]; do
		if running; then break; fi
		sleep 0.5
		i=$((i + 1))
	done
	running || { echo "finance-dashboard: server did not come up within 15s. Last log lines:" >&2; tail -n 15 "$LOG" >&2; exit 1; }
	echo "finance-dashboard: up"
fi

/usr/bin/open "$URL"
