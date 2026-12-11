#!/usr/bin/env bash
# 本地一键：校验 Python → 准备 venv → 启动主服务（内置 Web 控制台）
# Linux/macOS 支持 start、stop、status、restart；Windows Git Bash 支持前台启动。
#
# 用法（在 service 目录）:
#   ./start.sh
#
# 可选环境变量:
#   PYTHON_VERSION=3.11     目标 Python 主次版本
#   PYTHON_BIN=             显式指定 Python 可执行文件（跳过自动查找）
#   SKIP_SETUP=1            跳过 venv/依赖安装，仅启动服务
#   FAST_START=1            跳过 pip 安装（venv 须已完整）；未设置时若依赖已就绪也会自动跳过
#   SKIP_SYSTEM_CHECK=1     跳过 ffmpeg 等系统依赖警告
#
# 主服务不下载或加载语音模型；VAD / ASR / LLM / TTS 由外部实时服务负责。

set -euo pipefail
ROOT="$(cd "$(dirname "$0")" && pwd)"
# shellcheck source=/dev/null
source "$ROOT/scripts/platform.sh"

if (( $# > 1 )); then echo "用法: $0 [start|stop|status|restart]" >&2; exit 2; fi
case "${1-}" in
  ""|start|stop|status|restart) ;;
  *) echo "用法: $0 [start|stop|status|restart]" >&2; exit 2 ;;
esac

if ! platform_is_windows; then
  cd "$ROOT"
  action="${1:-foreground}"
  # The controller runs on the system Python. uv provisions the separate app interpreter.
  for python in python3 "$ROOT/.venv/bin/python"; do
    if command -v "$python" >/dev/null; then exec "$python" scripts/server_control.py "$action"; fi
  done
  if [[ "$action" == stop || "$action" == status ]]; then
    echo "服务已停止"
    [[ "$action" == stop ]] && exit 0
    exit 3
  fi
  if command -v apt-get >/dev/null; then
    if [[ "$(id -u)" == 0 ]]; then
      apt-get update && apt-get install -y python3
    else
      sudo apt-get update && sudo apt-get install -y python3
    fi
  elif command -v brew >/dev/null; then
    brew install python
  else
    echo "控制脚本需要系统 Python 3。" >&2; exit 1
  fi
  exec python3 scripts/server_control.py "$action"
elif (( $# )); then
  echo "后台控制支持 Linux 和 macOS。Windows Git Bash 使用 ./start.sh 前台启动。" >&2
  exit 2
fi

_parse_python_version() {
  local v="${1:-3.11}"
  PY_MAJOR="${v%%.*}"
  local rest="${v#*.}"
  PY_MINOR="${rest%%.*}"
  PYTHON_MM="${PY_MAJOR}.${PY_MINOR}"
}
_parse_python_version "${PYTHON_VERSION:-3.11}"

ensure_python() {
  if [[ -n "${PYTHON_BIN:-}" ]]; then
    if platform_python_version_ok "$PYTHON_BIN" "$PY_MAJOR" "$PY_MINOR"; then
      PYTHON_BIN="$(platform_resolve_python_executable "$PYTHON_BIN")"
      echo "Python: $PYTHON_BIN"
      export PYTHON_BIN
      return 0
    fi
    echo "PYTHON_BIN=$PYTHON_BIN 不满足 Python ${PYTHON_MM}。" >&2
    exit 1
  fi

  if PYTHON_BIN="$(platform_find_python "$PYTHON_MM")"; then
    echo "Python: $PYTHON_BIN"
    export PYTHON_BIN
    return 0
  fi

  echo "未找到 Python ${PYTHON_MM}。" >&2
  if platform_is_windows; then
    echo "Windows 请从 https://www.python.org/downloads/ 安装，或使用: py -${PYTHON_MM}" >&2
  else
    echo "请用系统包管理器安装 python${PYTHON_MM} 与 venv 支持后重试。" >&2
  fi
  echo "也可显式指定: PYTHON_BIN=/path/to/python ./start.sh" >&2
  exit 1
}

setup_venv() {
  echo "[setup] venv（${PYTHON_MM} + requirements.txt）..."
  (
    cd "$ROOT"
    export PYTHON_BIN
    export SETUP_ONLY=1
    export FAST_START="${FAST_START:-0}"
    platform_run_sh "$ROOT/scripts/setup_venv.sh"
  )
}

venvs_look_ready() {
  local py
  py="$(platform_venv_python "$ROOT" 2>/dev/null)" || return 1
  "$py" -c "import numpy, websockets, yaml, opuslib_next, croniter, fastapi, uvicorn, deskbot_server" >/dev/null 2>&1 || return 1
}

ensure_local_scripts() {
  if [[ ! -f "$ROOT/scripts/setup_venv.sh" ]]; then
    echo "缺少脚本: $ROOT/scripts/setup_venv.sh" >&2
    exit 1
  fi
}

deskbot_venv_python() {
  platform_venv_python "$ROOT" || {
    echo "未找到 .venv，请先完成 setup（不要设 SKIP_SETUP=1）。" >&2
    exit 1
  }
}

ensure_deskbot_env() {
  if [[ ! -f "$ROOT/.env" && -f "$ROOT/.env.example" ]]; then
    cp "$ROOT/.env.example" "$ROOT/.env"
    echo "[setup] 已从 .env.example 创建 .env"
  fi

  if [[ -f "$ROOT/.env" ]]; then
    # shellcheck source=/dev/null
    set -a && source "$ROOT/.env" && set +a
  fi
}

run_services() {
  trap 'trap - INT TERM EXIT; kill 0 2>/dev/null || true' INT TERM EXIT

  cd "$ROOT"
  exec env SKIP_SETUP=1 bash "$ROOT/scripts/setup_venv.sh"
}

# --- main ---
ensure_python
platform_warn_system_deps
ensure_local_scripts

if [[ "${SKIP_SETUP:-0}" != "1" ]]; then
  if [[ "${FAST_START:-0}" != "1" ]] && venvs_look_ready; then
    echo "[setup] 检测到 venv 依赖已就绪，跳过 pip 安装（等同 FAST_START=1）。"
    export FAST_START=1
  fi
  setup_venv
else
  echo "SKIP_SETUP=1，跳过 venv/依赖安装。"
fi

ensure_deskbot_env

run_services
