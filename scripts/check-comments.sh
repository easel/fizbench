#!/bin/sh
set -eu
cd "$(git rev-parse --show-toplevel)"
exec uv run python skills/helix/scripts/check-comments.py --base "${1:-origin/main}"