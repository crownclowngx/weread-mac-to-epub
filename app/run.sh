#!/bin/zsh
# 启动桌面面板：自动选择带可用 Tkinter 的 Python。
# 说明：macOS 自带 Python 的 Tk 8.5 在 macOS 14/15 上存在窗口无法显示的兼容问题，
#       推荐 Brew Python 3.14 + `brew install python-tk@3.14`（Tk 9）。
set -e
cd "$(dirname "$0")"

for candidate in /opt/homebrew/bin/python3.14 python3.14 python3.13 python3.12 python3; do
  if command -v "$candidate" >/dev/null 2>&1 \
     && "$candidate" -c "import tkinter" >/dev/null 2>&1; then
    exec "$candidate" -m weread_app.main "$@"
  fi
done

echo "未找到带 Tkinter 的 Python。安装方式："
echo "  brew install python-tk@3.14"
exit 1
