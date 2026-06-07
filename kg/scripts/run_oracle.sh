#!/usr/bin/env bash
# Run the assessment oracle — maps README + ASSESSMENT requirements to pytest checks.
set -euo pipefail
cd "$(dirname "$0")/.."
uv run pytest tests/test_assessment_oracle.py -v --tb=no "$@"
