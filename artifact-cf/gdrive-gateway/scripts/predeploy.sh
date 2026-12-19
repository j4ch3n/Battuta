#!/usr/bin/env bash
# Pre-deploy check for gdrive-gateway: the root folder ID must be a bare Drive ID.
set -euo pipefail

if [[ ! "${GDRIVE_ARTIFACT_ROOT_FOLDER_ID:-}" =~ ^[A-Za-z0-9_-]+$ ]]; then
  echo "Invalid GDRIVE_ARTIFACT_ROOT_FOLDER_ID" >&2
  exit 1
fi
