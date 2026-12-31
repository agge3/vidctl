#!/usr/bin/env bash
# MediaMTX runOnReady hook: $SRV_DIR/<path>.m3u exists while the stream is up

SCRIPT_DIR="$(dirname "$(realpath "${BASH_SOURCE[0]}")")"

# precedence: global env > .env
env=$(export -p)
set -a
source "$SCRIPT_DIR"/.env
set +a
eval "$env"

if [[ -z "$SRV_DIR" || -z "$HOST" || -z "$PORT" ]]; then
	echo "ERROR: missing required environment variables" >&2
	exit 1
fi

M3U="$SRV_DIR/${MTX_PATH//\//_}.m3u"

trap 'rm -f "$M3U"; kill "$TAIL" 2>/dev/null' EXIT
trap 'exit 0' INT TERM

printf '#EXTM3U\nrtmp://%s:%s/%s\n' "$HOST" "$PORT" "$MTX_PATH" >"$M3U"

# MediaMTX sends SIGINT when the stream ends; this also ends if MediaMTX dies without sending it
tail --pid="$PPID" -f /dev/null &
TAIL=$!
wait "$TAIL"
