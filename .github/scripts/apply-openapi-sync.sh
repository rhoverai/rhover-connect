#!/usr/bin/env bash
# Apply the files an OpenAPI sync wrote to this checkout, and nothing else.
#
#   apply-openapi-sync.sh <staged directory>
#
# The OpenAPI sync workflow generates and tests the SDKs in a job that holds
# no write access, and hands its result to the job that opens the pull request
# as a staged directory: written.txt lists the repository paths the sync
# changed or deleted, files/ holds the changed ones. This script is the only
# thing the second job does with it. It copies a file only when its path is
# one a sync may write, deletes only a retired overlay, refuses links, and
# refuses a package file that changed in more than its contract version line.
# It runs nothing from the staged directory.
set -euo pipefail

staged="${1:?usage: apply-openapi-sync.sh <staged directory>}"

allowed='^(openapi/(partner|partner\.source|sdk-surface)\.json|openapi/overlays/[A-Za-z0-9_-]+\.json|packages/sdk-js/src/generated/operations\.ts|packages/sdk-js/package\.json|python/src/rhover/_generated/[a-z_]+\.py|python/pyproject\.toml)$'
removable='^openapi/overlays/[A-Za-z0-9_-]+\.json$'
# A sync rewrites only the contract version these two declare: one line each.
metadata="packages/sdk-js/package.json python/pyproject.toml"
max_files=32

fail() {
  echo "apply-openapi-sync: $*" >&2
  exit 1
}

list="$staged/written.txt"
if [ ! -f "$list" ] || [ -L "$list" ]; then
  fail "the staged directory has no list of written files"
fi

count=0
while IFS= read -r path || [ -n "$path" ]; do
  [ -n "$path" ] || continue
  count=$((count + 1))
  [ "$count" -le "$max_files" ] || fail "more than $max_files files: not what a sync writes"
  [[ "$path" =~ $allowed ]] || fail "refusing $path: not a file a sync writes"
  source="$staged/files/$path"
  if [ -L "$source" ] || [ -L "$path" ]; then
    fail "refusing $path: a link"
  elif [ -f "$source" ]; then
    mkdir -p "$(dirname "$path")"
    cp "$source" "$path"
  elif [ ! -e "$source" ] && [[ "$path" =~ $removable ]]; then
    rm -f -- "$path"
  else
    fail "refusing $path: listed but not staged, and only a retired overlay may be deleted"
  fi
done < "$list"
[ "$count" -ge 1 ] || fail "the list of written files is empty"

for file in $metadata; do
  stat="$(git diff --numstat -- "$file")"
  [ -n "$stat" ] || continue
  read -r added deleted _ <<< "$stat"
  if [ "$added" != 1 ] || [ "$deleted" != 1 ]; then
    fail "refusing $file: a sync changes only its contract version line (+$added -$deleted)"
  fi
done

echo "applied $count file(s)"
