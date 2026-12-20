#!/usr/bin/env bash
set -euo pipefail

# One-click installer & upgrader for 论文伴读台 (Paper Companion) Antigravity plugin (macOS / Linux)

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PLUGIN_DIR="${HOME}/.gemini/config/plugins/paper-companion"
LIBRARY_ROOT=""
AUTHOR=""
USE_SYSTEM_PYTHON=0
SKIP_DEPS=0
NON_INTERACTIVE=0

usage() {
  cat <<'EOF'
Usage: ./install.sh [options]

Options:
  --library-root PATH    Local PDF library directory
  --plugin-dir PATH      Target Antigravity plugin directory (default: ~/.gemini/config/plugins/paper-companion)
  --author NAME          Default PDF annotation author name (default: Reader)
  --use-system-python    Use system Python instead of creating an isolated .venv
  --skip-deps            Skip pip install of requirements.txt
  -y, --yes              Non-interactive mode (use defaults without prompting)
  -h, --help             Show this help message
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --library-root) LIBRARY_ROOT="${2:?Missing value for --library-root}"; shift 2 ;;
    --plugin-dir) PLUGIN_DIR="${2:?Missing value for --plugin-dir}"; shift 2 ;;
    --author) AUTHOR="${2:?Missing value for --author}"; shift 2 ;;
    --use-system-python) USE_SYSTEM_PYTHON=1; shift ;;
    --skip-deps) SKIP_DEPS=1; shift ;;
    -y|--yes|--non-interactive) NON_INTERACTIVE=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unknown option: $1" >&2; usage; exit 1 ;;
  esac
done

find_python310() {
  for cand in python3 python; do
    if command -v "$cand" >/dev/null 2>&1; then
      local found
      found="$("$cand" -c 'import sys; print(sys.executable if sys.version_info >= (3, 10) else "")' 2>/dev/null || true)"
      if [[ -n "$found" ]]; then
        echo "$found"
        return 0
      fi
    fi
  done
  return 1
}

echo "[Paper Companion] Detecting Python 3.10+..."
BASE_PYTHON="$(find_python310 || true)"
if [[ -z "$BASE_PYTHON" ]]; then
  echo "[ERROR] Python 3.10 or newer is required. Please install Python 3.10+ and re-run." >&2
  exit 1
fi
echo "[OK] Found Python: ${BASE_PYTHON}"

EXISTING_CONFIG="${PLUGIN_DIR}/mcp_config.json"
EXISTING_LIB=""
EXISTING_AUTHOR=""
if [[ -f "$EXISTING_CONFIG" ]]; then
  EXISTING_LIB="$("$BASE_PYTHON" -c 'import json, sys; d=json.load(open(sys.argv[1], encoding="utf-8")); print(d.get("mcpServers",{}).get("reader",{}).get("env",{}).get("PAPER_LIBRARY_ROOT",""))' "$EXISTING_CONFIG" 2>/dev/null || true)"
  EXISTING_AUTHOR="$("$BASE_PYTHON" -c 'import json, sys; d=json.load(open(sys.argv[1], encoding="utf-8")); print(d.get("mcpServers",{}).get("reader",{}).get("env",{}).get("PAPER_COMPANION_AUTHOR",""))' "$EXISTING_CONFIG" 2>/dev/null || true)"
fi

if [[ -z "$LIBRARY_ROOT" ]]; then
  if [[ -n "$EXISTING_LIB" ]]; then
    LIBRARY_ROOT="$EXISTING_LIB"
    echo "[Paper Companion] Upgrade detected — preserving existing library path: ${LIBRARY_ROOT}"
  else
    DEFAULT_LIB="${HOME}/Documents/PaperCompanionLibrary"
    if [[ "$NON_INTERACTIVE" -eq 1 ]]; then
      LIBRARY_ROOT="$DEFAULT_LIB"
    else
      echo ""
      echo "请输入你的本地 PDF 文献库目录（直接回车使用默认路径）:"
      echo "  默认: ${DEFAULT_LIB}"
      read -r -p "文献库路径: " INPUT_PATH
      LIBRARY_ROOT="${INPUT_PATH:-$DEFAULT_LIB}"
    fi
  fi
fi

# Expand leading ~ if entered interactively
LIBRARY_ROOT="${LIBRARY_ROOT/#\~/$HOME}"
mkdir -p "$LIBRARY_ROOT"
LIBRARY_ROOT="$(cd "$LIBRARY_ROOT" && pwd)"

if [[ -z "$AUTHOR" ]]; then
  AUTHOR="${EXISTING_AUTHOR:-Reader}"
fi

echo "[Paper Companion] Installing plugin files to ${PLUGIN_DIR} ..."
mkdir -p "${PLUGIN_DIR}/assets" "${PLUGIN_DIR}/paper_core" "${PLUGIN_DIR}/ui" "${PLUGIN_DIR}/data"
PLUGIN_DIR="$(cd "$PLUGIN_DIR" && pwd)"

cp "${REPO_ROOT}/plugin.json" "${PLUGIN_DIR}/plugin.json"
cp "${REPO_ROOT}/README.md" "${PLUGIN_DIR}/README.md"
cp "${REPO_ROOT}/requirements.txt" "${PLUGIN_DIR}/requirements.txt"
cp "${REPO_ROOT}/run_server.py" "${PLUGIN_DIR}/run_server.py"
cp "${REPO_ROOT}/assets/logo.svg" "${PLUGIN_DIR}/assets/logo.svg"
cp "${REPO_ROOT}/ui/reader.html" "${PLUGIN_DIR}/ui/reader.html"
cp "${REPO_ROOT}"/paper_core/*.py "${PLUGIN_DIR}/paper_core/"

RUNTIME_PYTHON="$BASE_PYTHON"
if [[ "$USE_SYSTEM_PYTHON" -eq 0 ]]; then
  VENV_DIR="${PLUGIN_DIR}/.venv"
  if [[ ! -x "${VENV_DIR}/bin/python" ]]; then
    echo "[Paper Companion] Creating isolated Python virtual environment in ${VENV_DIR} ..."
    "$BASE_PYTHON" -m venv "$VENV_DIR"
  fi
  RUNTIME_PYTHON="${VENV_DIR}/bin/python"
fi

if [[ "$SKIP_DEPS" -eq 0 ]]; then
  echo "[Paper Companion] Installing Python dependencies (pymupdf, Pillow)..."
  "$RUNTIME_PYTHON" -m pip install --disable-pip-version-check -r "${PLUGIN_DIR}/requirements.txt"
fi

DATA_DIR="${PLUGIN_DIR}/data"
SERVER_SCRIPT="${PLUGIN_DIR}/run_server.py"

if [[ -f "${PLUGIN_DIR}/mcp_config.json" ]]; then
  cp "${PLUGIN_DIR}/mcp_config.json" "${PLUGIN_DIR}/mcp_config.json.bak"
fi

"$BASE_PYTHON" - "${PLUGIN_DIR}/mcp_config.json" "$RUNTIME_PYTHON" "$SERVER_SCRIPT" "$LIBRARY_ROOT" "$DATA_DIR" "$AUTHOR" <<'PY'
import json, os, sys, tempfile
from pathlib import Path

cfg_path = Path(sys.argv[1])
py_exe, server_py, lib_root, data_dir, author = sys.argv[2:7]

cfg = {}
if cfg_path.is_file():
    try:
        loaded = json.loads(cfg_path.read_text(encoding="utf-8"))
        if isinstance(loaded, dict):
            cfg = loaded
    except Exception:
        cfg = {}

servers = cfg.get("mcpServers")
if not isinstance(servers, dict):
    servers = {}
reader = servers.get("reader")
if not isinstance(reader, dict):
    reader = {}
env_map = reader.get("env")
if not isinstance(env_map, dict):
    env_map = {}

env_map["PAPER_LIBRARY_ROOT"] = lib_root
if not env_map.get("PAPER_COMPANION_DATA_DIR"):
    env_map["PAPER_COMPANION_DATA_DIR"] = data_dir
env_map["PAPER_COMPANION_AUTHOR"] = author

reader["command"] = py_exe
reader["args"] = [server_py]
reader["env"] = env_map
servers["reader"] = reader
cfg["mcpServers"] = servers

fd, tmp_name = tempfile.mkstemp(dir=str(cfg_path.parent), prefix=".mcp_config_", suffix=".tmp")
tmp_path = Path(tmp_name)
try:
    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
        f.write("\n")
    os.replace(tmp_path, cfg_path)
except Exception:
    tmp_path.unlink(missing_ok=True)
    raise
PY

echo "[Paper Companion] Running health check (--doctor)..."
PAPER_LIBRARY_ROOT="$LIBRARY_ROOT" PAPER_COMPANION_DATA_DIR="$DATA_DIR" PAPER_COMPANION_AUTHOR="$AUTHOR" \
  "$RUNTIME_PYTHON" "$SERVER_SCRIPT" --doctor

echo ""
echo "[OK] 论文伴读台 (Paper Companion) 已成功安装到 Antigravity！"
echo "  插件目录 : ${PLUGIN_DIR}"
echo "  文献目录 : ${LIBRARY_ROOT}"
echo "  数据目录 : ${DATA_DIR}"
echo ""
echo "下一步："
echo "  1. 将你的 PDF 论文放入文献目录，或打开伴读台后点击顶部「导入PDF」。"
echo "  2. 在 Antigravity 中打开 Customizations / Plugins，确认启用「论文伴读台」（若未立即显示请刷新或重启 Antigravity）。"
echo "  3. 日后升级只需 git pull 后重新运行 ./install.sh，你的文献与阅读进度会自动保留。"
