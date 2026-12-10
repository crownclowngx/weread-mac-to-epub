#!/bin/zsh
# 以“拒绝一切网络”的进程级沙箱运行（macOS sandbox-exec，仅限制本进程，系统网络不受影响）。
# 自动选择带可用 Tkinter 的 Python，优先 Brew Python 3.14（Tk 9）。
set -e
cd "$(dirname "$0")"

PY=""
for candidate in /opt/homebrew/bin/python3.14 python3.14 python3.13 python3.12 python3; do
  if command -v "$candidate" >/dev/null 2>&1 \
     && "$candidate" -c "import tkinter" >/dev/null 2>&1; then
    PY="$candidate"
    break
  fi
done
if [ -z "$PY" ]; then
  echo "未找到带 Tkinter 的 Python。安装方式：brew install python-tk@3.14"
  exit 1
fi

exec sandbox-exec -p '(version 1) (allow default) (deny network*)' \
  "$PY" -m weread_app.main "$@"
