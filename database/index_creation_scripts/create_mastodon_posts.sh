#!/usr/bin/env bash
# Group 03
# Arnav Bansal
# Pranjal Dwivedi
# James WANG
# Fredrik Naesheim
# Olav Mortveit

set -euo pipefail

script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
mapping_file="${script_dir}/../mappings/mastodon_posts.json"
es_url="${ES_URL:-https://127.0.0.1:9200}"
auth_args=()
body_file="${mapping_file}"
tmp_file=""

cleanup() {
  if [[ -n "${tmp_file}" && -f "${tmp_file}" ]]; then
    rm -f "${tmp_file}"
  fi
}
trap cleanup EXIT

if [[ -v ES_USER || -v ES_PASSWORD ]]; then
  if [[ ! -v ES_USER || ! -v ES_PASSWORD ]]; then
    echo "ES_USER and ES_PASSWORD must be set together" >&2
    exit 1
  fi
  auth_args=(--user "${ES_USER}:${ES_PASSWORD}")
fi

if jq -e '.mastodon_posts.mappings' "${mapping_file}" >/dev/null; then
  tmp_file="$(mktemp)"
  jq '.mastodon_posts' "${mapping_file}" > "${tmp_file}"
  body_file="${tmp_file}"
fi

curl -XPUT -k "${es_url}/mastodon_posts" \
  -H "Content-Type: application/json" \
  --data @"${body_file}" \
  "${auth_args[@]}" | jq '.'
