#!/usr/bin/env bash
#
# Runs the media watcher and the build/serve loop concurrently.
# Both stop cleanly on Ctrl-C.

set -euo pipefail

BIN="$(go env GOPATH)/bin/coolstercodes"

if [ ! -x "$BIN" ]; then
  echo "Missing $BIN — run 'make install' first." >&2
  exit 1
fi

if [ -z "${MEDIA_BUCKET:-}" ] || [ -z "${MEDIA_BASE_URL:-}" ]; then
  echo "Set MEDIA_BUCKET and MEDIA_BASE_URL from the AWS stack outputs (see docs/aws-deployment.md)." >&2
  exit 1
fi

"$BIN" sync-media --watch &
media_pid=$!
"$BIN" loop &
server_pid=$!

cleanup() {
  for pid in "$media_pid" "$server_pid"; do
    if kill -0 "$pid" 2>/dev/null; then
      kill "$pid" 2>/dev/null || true
    fi
  done
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

while kill -0 "$media_pid" 2>/dev/null && kill -0 "$server_pid" 2>/dev/null; do
  sleep 1
done
if ! kill -0 "$media_pid" 2>/dev/null; then
  wait "$media_pid"
else
  wait "$server_pid"
fi
