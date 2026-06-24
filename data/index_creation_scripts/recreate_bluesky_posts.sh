#!/usr/bin/env bash
# Group 03
# Arnav Bansal
# Pranjal Dwivedi
# James WANG
# Fredrik Naesheim
# Olav Mortveit

set -euo pipefail

script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
mapping_file="${script_dir}/../mappings/bluesky_posts.json"
es_url="${ES_URL:-https://127.0.0.1:9200}"
auth_args=()

if [[ -v ES_USER || -v ES_PASSWORD ]]; then
  if [[ ! -v ES_USER || ! -v ES_PASSWORD ]]; then
    echo "ES_USER and ES_PASSWORD must be set together" >&2
    exit 1
  fi
  auth_args=(--user "${ES_USER}:${ES_PASSWORD}")
fi

curl -XDELETE -k "${es_url}/bluesky_posts" \
  "${auth_args[@]}" | jq '.'

curl -XPUT -k "${es_url}/bluesky_posts" \
  -H "Content-Type: application/json" \
  --data @"${mapping_file}" \
  "${auth_args[@]}" | jq '.'
