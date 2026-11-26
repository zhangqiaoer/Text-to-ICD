#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
export GRADIO_ANALYTICS_ENABLED=False
exec .venv/bin/python -m frontend.gradio_app
