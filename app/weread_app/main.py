"""程序入口。运行期零网络：启动即安装审计守卫，再加载其余模块。

用法:
  python3 -m weread_app.main                # 打开桌面面板（默认）
  python3 -m weread_app.main --selftest     # 自检：AES 向量 / 网络守卫 / 真实文件解密抽查
  python3 -m weread_app.main --scan         # 打印书库清单（JSON）
  python3 -m weread_app.main --extract-once <bookId> [--out DIR]

更严格的系统级断网启动：
  ./run_sandboxed.sh                        # sandbox-exec (deny network*) 包裹
"""
import argparse
import json
import os
import sys


def _selftest(container):
    from . import crypto, guard, locator
    ok = crypto.selftest()
    print("AES-128-CBC 向量自检:", "PASS" if ok else "FAIL")
    print("运行期网络守卫:", "PASS" if guard.verify_blocked() else "FAIL")
    if container:
        books = locator.list_cached_books(container)
        parsed = attempted = 0
        cache = {}
        for b in books:
            text_dir, files = locator.page_files(b["book_dir"])
            files = [f for f in files if f.endswith(".xhtml")
                     and f not in ("cover.xhtml", "copyright.xhtml")]
            for f in files[:1]:
                attempted += 1
                raw = open(os.path.join(text_dir, f), "rb").read()
                if crypto.is_wr721(raw):
                    pt = crypto.decrypt_container(raw, container.vid, cache)
                    if pt.lstrip().startswith(b"<"):
                        parsed += 1
            if attempted >= 3:
                break
        print(f"真实文件解密抽查: {parsed}/{attempted}",
              "PASS" if attempted and parsed == attempted else
              ("未缓存可抽查" if not attempted else "FAIL"))
        print("容器:", container.books_root)
    else:
        print("容器: 未找到（微信读书未安装或未登录）")


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="weread_app",
        description="微信读书本地离线归档（运行期零网络）")
    parser.add_argument("--selftest", action="store_true", help="运行自检")
    parser.add_argument("--scan", action="store_true", help="打印书库清单后退出")
    parser.add_argument("--extract-once", metavar="BOOK_ID", help="提取指定书籍后退出")
    parser.add_argument("--out", help="extract-once 的输出目录（默认用应用默认目录）")
    parser.add_argument("--epub", action="store_true",
                        help="配合 --extract-once：提取后同时生成 EPUB")
    parser.add_argument("--md-to-epub", metavar="MD_PATH", action="append", default=[],
                        help="把已有 Markdown 转成 EPUB 后退出（可重复）")
    parser.add_argument("--epub-all", nargs="?", const="", metavar="ROOT",
                        help="扫描 ROOT 下已导出的 Markdown 并在原目录批量生成 EPUB"
                             "（省略 ROOT 则用默认输出目录）")
    parser.add_argument("--clean-notes", nargs="?", const="", metavar="ROOT",
                        help="清理已导出 Markdown 中的「注」角标（note.png）引用并删除对应图片"
                             "（省略 ROOT 则用默认输出目录）")
    args = parser.parse_args(argv)

    from . import guard
    guard.install()

    if args.md_to_epub:
        from .epub import build_epub_from_markdown
        for md in args.md_to_epub:
            result = build_epub_from_markdown(md)
            print(json.dumps(result, ensure_ascii=False))
        return 0

    if args.epub_all is not None:
        from .epub import build_epubs_in_root
        root = args.epub_all or os.path.expanduser("~/Documents/WereadLibrary")
        if not os.path.isdir(root):
            print("目录不存在:", root)
            return 2
        for result in build_epubs_in_root(root):
            print(json.dumps(result, ensure_ascii=False))
        return 0

    if args.clean_notes is not None:
        import re as _re
        from .epub import find_markdowns
        root = args.clean_notes or os.path.expanduser("~/Documents/WereadLibrary")
        if not os.path.isdir(root):
            print("目录不存在:", root)
            return 2
        line_re = _re.compile(
            r"(?i)^!\[[^\]]*\]\(images/note(@\d+x)?\.(png|jpe?g|gif|webp)\)$")
        img_re = _re.compile(r"(?i)^note(@\d+x)?\.(png|jpe?g|gif|webp)$")
        removed_lines = removed_images = 0
        for md in find_markdowns(root):
            lines = open(md, encoding="utf-8").read().splitlines()
            kept = [ln for ln in lines if not line_re.match(ln.strip())]
            if len(kept) != len(lines):
                removed_lines += len(lines) - len(kept)
                with open(md, "w", encoding="utf-8") as f:
                    f.write("\n".join(kept) + "\n")
            img_dir = os.path.join(os.path.dirname(md), "images")
            if os.path.isdir(img_dir):
                for f in os.listdir(img_dir):
                    if img_re.match(f):
                        os.remove(os.path.join(img_dir, f))
                        removed_images += 1
        print(json.dumps({"root": root, "removed_md_lines": removed_lines,
                          "removed_images": removed_images}, ensure_ascii=False))
        return 0

    from . import locator
    container = locator.find_container()

    if args.selftest:
        _selftest(container)
        return 0

    if not container:
        print("未找到微信读书本地容器（请先安装并登录微信读书）。")
        return 2

    if args.scan:
        print(json.dumps(locator.list_cached_books(container),
                         ensure_ascii=False, indent=2))
        return 0

    from .store import Store
    store = Store()

    if args.extract_once:
        from . import extractor
        books = {b["book_id"]: b for b in locator.list_cached_books(container)}
        book = books.get(args.extract_once)
        if not book:
            print("书不在缓存列表中:", args.extract_once)
            return 2
        out_dir = args.out or store.default_out_dir()
        stats = extractor.extract_book(container, book, out_dir)
        if args.epub:
            from .epub import build_epub_from_markdown
            md_path = os.path.join(
                out_dir, extractor.sanitize_name(book["title"]) + ".md")
            if os.path.isfile(md_path):
                stats["epub"] = build_epub_from_markdown(md_path)["epub"]
        print(json.dumps(stats, ensure_ascii=False))
        return 0

    from .watcher import Engine
    from .ui import run_ui
    engine = Engine(container, store)
    engine.start()
    try:
        run_ui(engine, store)
    finally:
        engine.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
