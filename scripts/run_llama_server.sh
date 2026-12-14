#!/usr/bin/env bash
# Start llama.cpp's OpenAI-compatible HTTP server for the backend.
#
# Settings come from the environment, falling back to LLM_* lines in the repo's .env, then to
# defaults. Only LLM_* keys are read from .env (it is parsed, never sourced/executed).
#
#   scripts/run_llama_server.sh                      # defaults / .env
#   LLM_MODEL_PATH=models/llm/other.gguf scripts/run_llama_server.sh
#   scripts/run_llama_server.sh --verbose            # extra args are passed to llama-server
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ENV_FILE="${REPO_ROOT}/.env"

env_or_dotenv() {
  local key="$1" default="$2" value="${!1:-}"
  if [[ -z "${value}" && -f "${ENV_FILE}" ]]; then
    # Last matching KEY=value line; strip inline comments, surrounding whitespace and quotes.
    value="$(grep -E "^${key}=" "${ENV_FILE}" | tail -n1 | cut -d= -f2- \
      | sed -E 's/[[:space:]]+#.*$//; s/^[[:space:]]+|[[:space:]]+$//g; s/^"(.*)"$/\1/')"
  fi
  echo "${value:-${default}}"
}

SERVER_BIN="$(env_or_dotenv LLM_SERVER_BIN llama-server)"
MODEL_PATH="$(env_or_dotenv LLM_MODEL_PATH models/llm/Qwen3-4B-Instruct-2507-Q4_K_M.gguf)"
CTX_SIZE="$(env_or_dotenv LLM_CTX_SIZE 8192)"
THREADS="$(env_or_dotenv LLM_THREADS 6)"
HOST="$(env_or_dotenv LLM_HOST 127.0.0.1)"
PORT="$(env_or_dotenv LLM_PORT 8080)"

[[ "${MODEL_PATH}" = /* ]] || MODEL_PATH="${REPO_ROOT}/${MODEL_PATH}"

if [[ "${SERVER_BIN}" == */* ]]; then
  if [[ ! -x "${SERVER_BIN}" ]]; then
    echo "error: LLM_SERVER_BIN is not an executable file: ${SERVER_BIN}" >&2
    exit 1
  fi
elif ! command -v "${SERVER_BIN}" >/dev/null 2>&1; then
  echo "error: ${SERVER_BIN} not found on PATH. Install llama.cpp or set LLM_SERVER_BIN" >&2
  echo "       (see models/README.md)." >&2
  exit 1
fi
if [[ ! -f "${MODEL_PATH}" ]]; then
  echo "error: model file not found: ${MODEL_PATH}" >&2
  echo "       run: cd backend && uv run --extra ml python ../scripts/download_models.py" >&2
  exit 1
fi

echo "llama-server ($("${SERVER_BIN}" --version 2>&1 | grep -m1 -o 'build [0-9]*')): model=${MODEL_PATH} ctx=${CTX_SIZE} threads=${THREADS} http://${HOST}:${PORT}"
# --parallel 1: a single slot keeps the KV cache to one context (RAM) and serves one user well.
# --jinja: use the model's own chat template from the GGUF metadata.
exec "${SERVER_BIN}" \
  --model "${MODEL_PATH}" \
  --ctx-size "${CTX_SIZE}" \
  --threads "${THREADS}" \
  --host "${HOST}" \
  --port "${PORT}" \
  --parallel 1 \
  --jinja \
  "$@"
