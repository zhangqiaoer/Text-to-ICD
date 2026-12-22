#!/usr/bin/env bash
set -euo pipefail

cd -- "$(dirname -- "${BASH_SOURCE[0]}")"

ICD_IMAGE="${ICD_IMAGE:-icd-coding-system:env}"
IMAGE_TAR="${IMAGE_TAR:-icd-coding-system-env.tar}"
API_PORT="${API_PORT:-8006}"
UI_PORT="${UI_PORT:-17860}"

export ICD_IMAGE API_PORT UI_PORT

compose_cmd() {
  if docker compose version >/dev/null 2>&1; then
    docker compose "$@"
  elif command -v docker-compose >/dev/null 2>&1; then
    docker-compose "$@"
  else
    echo "ERROR: Neither 'docker compose' nor 'docker-compose' is available." >&2
    exit 1
  fi
}

ensure_dirs_and_env() {
  mkdir -p data logs models
  if [[ ! -f .env ]]; then
    if [[ -f .env.example ]]; then
      cp .env.example .env
      echo "Created .env from .env.example. Please verify settings before production use."
    else
      touch .env
    fi
  fi
}

ensure_image() {
  if docker image inspect "${ICD_IMAGE}" >/dev/null 2>&1; then
    return 0
  fi
  if [[ -f "${IMAGE_TAR}" ]]; then
    echo "Image '${ICD_IMAGE}' not found locally. Loading from ${IMAGE_TAR}..."
    docker load -i "${IMAGE_TAR}"
  else
    echo "Image '${ICD_IMAGE}' not found and '${IMAGE_TAR}' does not exist." >&2
    echo "Run: bash docker_start.sh build   (or place ${IMAGE_TAR} in this directory)" >&2
    exit 1
  fi
}

cmd="${1:-up}"
case "${cmd}" in
  build)
    echo "Building runtime-only image: ${ICD_IMAGE} (BASE_IMAGE=${BASE_IMAGE:-python:3.12-slim})"
    compose_cmd build api
    ;;
  save)
    echo "Saving image '${ICD_IMAGE}' to ${IMAGE_TAR}..."
    docker save -o "${IMAGE_TAR}" "${ICD_IMAGE}"
    echo "Saved: ${IMAGE_TAR}"
    ;;
  load)
    if [[ ! -f "${IMAGE_TAR}" ]]; then
      echo "ERROR: Image tar '${IMAGE_TAR}' not found." >&2
      exit 1
    fi
    docker load -i "${IMAGE_TAR}"
    ;;
  up)
    ensure_dirs_and_env
    ensure_image
    compose_cmd up -d --no-build
    echo "Services started."
    echo "  API: http://127.0.0.1:${API_PORT}/icdcoding/recommend"
    echo "  Health: http://127.0.0.1:${API_PORT}/api/v1/health"
    echo "  Gradio UI: http://127.0.0.1:${UI_PORT}"
    ;;
  restart)
    ensure_dirs_and_env
    ensure_image
    compose_cmd restart
    ;;
  down)
    compose_cmd down
    ;;
  status)
    compose_cmd ps
    curl -sS "http://127.0.0.1:${API_PORT}/api/v1/health" || true
    echo ""
    ;;
  logs)
    shift || true
    compose_cmd logs -f --tail=100 "$@"
    ;;
  *)
    echo "Usage: bash docker_start.sh {build|save|load|up|restart|down|status|logs}"
    exit 1
    ;;
esac
