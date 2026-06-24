#!/bin/sh
# Group 03
# Arnav Bansal
# Pranjal Dwivedi
# James WANG
# Fredrik Naesheim
# Olav Mortveit

set -eu

# Fission runs this only when building the sentiment-analyze source package.
# It is not a deployment script; `fission spec apply` calls it automatically.
SCRIPT_DIR="$(CDPATH= cd "$(dirname "$0")" && pwd)"

# The Python environment builder expects the final runnable archive in DEPLOY_PKG.
mkdir -p "${DEPLOY_PKG}"
pip3 install --no-cache-dir -r "${SCRIPT_DIR}/requirements-sentiment-analyze.txt" -t "${DEPLOY_PKG}"
cp "${SCRIPT_DIR}/sentiment_analyze.py" "${DEPLOY_PKG}/sentiment_analyze.py"
