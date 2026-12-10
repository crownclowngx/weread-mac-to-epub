#!/usr/bin/env python3
"""把提取出的 Markdown（含本地 images/）转换成 EPUB3（零网络、纯标准库）。

用法:
  python3 tools/md_to_epub.py <book.md> [更多 .md ...]
  python3 tools/md_to_epub.py --root <导出根目录>        # 批量：就地生成到各书目录
输出为与 md 同目录、同名的 .epub 文件（--root 模式默认跳过已是最新的）。
"""
import argparse
import os
import sys

_APP_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "app"))
sys.path.insert(0, _APP_DIR)

from weread_app.epub import (  # noqa: E402
    build_epub_from_markdown, build_epubs_in_root)


def main():
    ap = argparse.ArgumentParser(description="Markdown → EPUB3（零网络）")
    ap.add_argument("md", nargs="*", help="Markdown 文件路径（可多个）")
    ap.add_argument("--root", help="导出根目录：批量扫描并就地生成 EPUB")
    ap.add_argument("--out", help="输出 .epub 路径（仅单文件时可用）")
    ap.add_argument("--force", action="store_true", help="--root 模式下不跳过已是最新的")
    args = ap.parse_args()

    if args.root:
        for result in build_epubs_in_root(args.root, skip_fresh=not args.force):
            if "skipped" in result:
                print(f"[SKIP] {result['markdown']}（已是最新）")
            else:
                print(f"[OK] {result['title']}: {result['chapters']} 章, "
                      f"{result['images']} 张图, {result['size']} 字节 -> {result['epub']}")
        return

    if not args.md:
        ap.error("请提供 Markdown 文件，或使用 --root 批量模式")
    for md in args.md:
        result = build_epub_from_markdown(md, args.out if len(args.md) == 1 else None)
        print(f"[OK] {result['title']}: {result['chapters']} 章, "
              f"{result['images']} 张图, {result['size']} 字节 -> {result['epub']}")


if __name__ == "__main__":
    main()
