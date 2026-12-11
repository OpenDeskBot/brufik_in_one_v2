#!/usr/bin/env bash
# Run from service/. Install OS packages only when missing.
set -euo pipefail

case "$(uname -s)" in
  Darwin)
    missing=()
    command -v ffmpeg >/dev/null || missing+=(ffmpeg)
    if ! python3 -c 'import ctypes.util; assert ctypes.util.find_library("opus")' 2>/dev/null; then
      missing+=(opus)
    fi
    if (( ${#missing[@]} )); then
      command -v brew >/dev/null || { echo "请先安装 Homebrew，以便安装 ${missing[*]}" >&2; exit 1; }
      brew install "${missing[@]}"
    fi
    ;;
  Linux)
    if command -v apt-get >/dev/null; then
      missing=()
      for pkg in ca-certificates curl git unzip ffmpeg libopus0 libsndfile1 libgl1 libegl1 libgles2 build-essential; do
        [[ "$(dpkg-query -W -f='${Status}' "$pkg" 2>/dev/null || true)" == "install ok installed" ]] || missing+=("$pkg")
      done
      if (( ${#missing[@]} )); then
        apt=(apt-get)
        if [[ "$(id -u)" != 0 ]]; then apt=(sudo apt-get); fi
        "${apt[@]}" update
        "${apt[@]}" install -y --no-install-recommends "${missing[@]}"
      fi
    else
      echo "此 Linux 发行版需预装 ffmpeg、libopus、图形库、curl、git、unzip 和 C/C++ 工具链。" >&2
      for cmd in curl git ffmpeg unzip c++; do command -v "$cmd" >/dev/null; done
    fi
    ;;
esac

uv="$(command -v uv || true)"
if [[ -z "$uv" ]]; then
  uv="$PWD/.run/bin/uv"
  if [[ ! -x "$uv" ]]; then
    installer="$(mktemp)"
    trap 'rm -f "$installer"' EXIT
    curl -fsSL --retry 3 https://astral.sh/uv/install.sh -o "$installer"
    UV_UNMANAGED_INSTALL="$PWD/.run/bin" sh "$installer"
  fi
fi

python="${PYTHON_BIN:-${PYTHON_VERSION:-3.11}}"
args=(sync --locked --no-dev --inexact --python "$python")
shopt -s nullglob
wheels=(src/deskbot_server/iotctl/wheels/miloco_miot-*.whl)
if (( ${#wheels[@]} )); then args+=(--extra miot); fi
export UV_PROJECT_ENVIRONMENT="$PWD/.venv"
"$uv" "${args[@]}"
if (( ${#wheels[@]} )); then
  # Only the SDK's cloud client is used in-process. Its optional MCP server
  # requires a different websockets major; [miot] declares the cloud dependencies.
  "$uv" pip install --python .venv/bin/python --no-deps "${wheels[0]}"
  PYTHONPATH=src/deskbot_server/iotctl .venv/bin/python -c 'from miot_ctl.session import MiotSession'
fi
.venv/bin/python -c 'import opuslib_next'
.venv/bin/python scripts/prepare_runtime.py install
