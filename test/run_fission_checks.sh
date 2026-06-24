#!/usr/bin/env bash
# Group 03
# Arnav Bansal
# Pranjal Dwivedi
# James WANG
# Fredrik Naesheim
# Olav Mortveit

set -euo pipefail

if command -v python3 >/dev/null 2>&1; then
  python_cmd=python3
elif command -v python >/dev/null 2>&1; then
  python_cmd=python
elif command -v py >/dev/null 2>&1; then
  python_cmd="py -3"
else
  echo "python not found" >&2
  exit 1
fi

${python_cmd} test/check_fission.py

for f in database/index_creation_scripts/*.sh; do
  bash -n "$f"
done

if ${python_cmd} -m pytest --version >/dev/null 2>&1; then
  ${python_cmd} -m pytest test/test_bluesky_harvester.py test/test_mastodon_harvester.py test/test_global_mastodon_harvester.py test/test_sentiment_enrichment.py -q
fi
