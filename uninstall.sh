#!/usr/bin/env bash
set -euo pipefail

PLUGIN_DIR="${HOME}/.gemini/config/plugins/paper-companion"
KEEP_DATA=0
FORCE=0

while [[ $# -gt 0 ]]; do
  case "$1" in
    --plugin-dir) PLUGIN_DIR="${2:?Missing value for --plugin-dir}"; shift 2 ;;
    --keep-data) KEEP_DATA=1; shift ;;
    -f|--force|-y|--yes) FORCE=1; shift ;;
    *) echo "Unknown option: $1" >&2; exit 1 ;;
  esac
done

PLUGIN_DIR="${PLUGIN_DIR/#\~/$HOME}"

if [[ -L "$PLUGIN_DIR" ]]; then
  echo "[ERROR] Refusing to remove symlink directory: ${PLUGIN_DIR}" >&2
  exit 1
fi

if [[ ! -d "$PLUGIN_DIR" ]]; then
  echo "[Paper Companion] Plugin directory not found: ${PLUGIN_DIR} (already uninstalled)."
  exit 0
fi

REAL_DIR="$(cd "$PLUGIN_DIR" && pwd -P)"
REAL_HOME="$(cd "$HOME" && pwd -P)"
if [[ "$REAL_DIR" == "/" || "$REAL_DIR" == "$REAL_HOME" ]]; then
  echo "[ERROR] Refusing to uninstall unsafe directory: ${REAL_DIR}" >&2
  exit 1
fi

MANIFEST="${REAL_DIR}/plugin.json"
if [[ ! -f "$MANIFEST" ]] || ! grep -Eq '"name"[[:space:]]*:[[:space:]]*"paper-companion"' "$MANIFEST"; then
  echo "[ERROR] Refusing to remove '${REAL_DIR}': missing valid paper-companion plugin.json manifest." >&2
  exit 1
fi

if [[ "$FORCE" -eq 0 ]]; then
  echo "即将卸载 Antigravity 插件目录：${REAL_DIR}"
  echo "注意：你的 PDF 文献库目录不会被删除。"
  read -r -p "确认卸载？(y/N): " ANS
  if [[ "$ANS" != "y" && "$ANS" != "Y" && "$ANS" != "yes" && "$ANS" != "YES" ]]; then
    echo "已取消卸载。"
    exit 0
  fi
fi

if [[ "$KEEP_DATA" -eq 1 ]]; then
  find "$REAL_DIR" -mindepth 1 -maxdepth 1 ! -name "data" -exec rm -rf {} +
  echo "[OK] 已卸载插件程序文件，保留了 ${REAL_DIR}/data 中的阅读数据。"
else
  rm -rf "$REAL_DIR"
  echo "[OK] 已完全卸载插件目录：${REAL_DIR}（你的 PDF 文献库完好无损）。"
fi
