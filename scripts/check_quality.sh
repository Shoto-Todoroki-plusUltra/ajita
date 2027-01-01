#!/bin/sh
set -eu
QWS_PYTHON="${QWS_PYTHON:-.venv-api/bin/python}"
"$QWS_PYTHON" -m ruff check src tests scripts
"$QWS_PYTHON" -m ruff format --check src tests scripts
"$QWS_PYTHON" scripts/export_openapi.py --check
npm --prefix frontend run types:check
npm --prefix frontend run format:check
