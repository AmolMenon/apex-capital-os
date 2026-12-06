#!/usr/bin/env bash
# Regenerate the pinned runtime lock (requirements.txt) from the top-level list.
set -euo pipefail
cd "$(dirname "$0")/.."
TOP="fastapi uvicorn[standard] sqlalchemy pydantic pydantic-settings python-multipart requests bcrypt PyJWT alembic psycopg2-binary PyMuPDF sse-starlette python-pptx python-docx openpyxl boto3 scrapy playwright"
tmp=$(mktemp -d)
python3 -m venv "$tmp/venv"
"$tmp/venv/bin/pip" install -q --upgrade pip
# shellcheck disable=SC2086
"$tmp/venv/bin/pip" install -q $TOP
{
  echo "# Runtime dependencies, fully pinned (Phase 0). Regenerate with scripts/lock_requirements.sh."
  echo "# Top-level: $TOP"
  "$tmp/venv/bin/pip" freeze | grep -v '^pip=='
} > requirements.txt
rm -rf "$tmp"
echo "requirements.txt updated; review the diff and run pip-audit."
