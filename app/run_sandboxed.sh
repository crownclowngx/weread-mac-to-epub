#!/bin/zsh
# 以“拒绝一切网络”的沙箱运行应用（macOS sandbox-exec，系统级硬保证）。
# 用法: ./run_sandboxed.sh [--selftest|--scan|--extract-once ID|（无参数=打开面板）]
set -e
cd "$(dirname "$0")"
PY="${PYTHON:-python3}"
exec sandbox-exec -p '(version 1) (allow default) (deny network*)' \
  "$PY" -m weread_app.main "$@"
