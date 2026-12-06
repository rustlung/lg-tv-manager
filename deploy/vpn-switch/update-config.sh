#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
if [[ $# -ne 2 || ( "$1" != upload && "$1" != profile ) ]]; then
    echo 'Usage: update-config.sh upload <upload-id> | profile <profile-id>' >&2
    exit 2
fi
exec .profile-venv/bin/python -m lg_tv_manager.vpn_switch "$1" "$2"
