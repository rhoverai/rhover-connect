#!/bin/sh
# The app routes without an SDK: one JSON POST per operation, from your server.
# RHOVER_BASE_URL is the API origin (production https://mcp.rhover.ai, or the sandbox's).
set -eu

call() {
  curl --silent --show-error --fail-with-body \
    --header "Authorization: Bearer $RHOVER_SECRET_KEY" \
    --header "Content-Type: application/json" \
    --header "Rhover-Contract-Version: 1" \
    --data "$2" \
    "$RHOVER_BASE_URL/v1/app/operations/$1"
  echo
}

call app.get '{}'
call specialty.list '{"profession": "lawyer"}'
