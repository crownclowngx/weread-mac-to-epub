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
    args = parser.parse_args(argv)

    from . import guard
    guard.install()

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
