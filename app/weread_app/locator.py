"""容器定位与书籍清单：只读访问微信读书沙盒，自动发现容器路径。"""
import glob
import json
import os
import re
import shutil
import sqlite3
import tempfile

CONTAINERS_GLOB = os.path.expanduser("~/Library/Containers/*/Data")


class Container:
    def __init__(self, data_dir, docs_dir, db_path, vid, books_root, global_cache):
        self.data_dir = data_dir
        self.docs_dir = docs_dir
        self.db_path = db_path
        self.vid = vid
        self.books_root = books_root
        self.global_cache = global_cache


def find_container():
    for data_dir in glob.glob(CONTAINERS_GLOB):
        docs = os.path.join(data_dir, "Documents")
        if not os.path.isdir(docs):
            continue
        for db in glob.glob(os.path.join(docs, "WeReadDB_*.db")):
            m = re.search(r"WeReadDB_(\d+)\.db$", db)
            if not m:
                continue
            vid = m.group(1)
            books = os.path.join(data_dir, "Library", vid, "Books")
            if os.path.isdir(books):
                cache = os.path.join(data_dir, "Library", "Caches",
                                     "com.hackemist.SDWebImageCache.default")
                return Container(data_dir, docs, db, vid, books, cache)
    return None


def snapshot_db(container):
    """复制 db + wal + shm 到临时目录（绝不连接活库）。返回 (tmpdir, db_path)。"""
    tmpdir = tempfile.mkdtemp(prefix="weread_db_")
    dst = os.path.join(tmpdir, "wr.db")
    for suffix in ("", "-wal", "-shm"):
        src = container.db_path + suffix
        if os.path.exists(src):
            shutil.copy2(src, dst + suffix)
    return tmpdir, dst


def load_book_meta(container):
    """从只读快照读取 {bookId: (title, author)}。"""
    tmpdir, db = snapshot_db(container)
    try:
        conn = sqlite3.connect(db)
        rows = conn.execute("SELECT bookId, title, author FROM WRBook").fetchall()
        conn.close()
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)
    return {bid: (title or bid, author or "") for bid, title, author in rows}


def _count_pages(book_dir):
    text_dir = os.path.join(book_dir, "Text")
    if os.path.isdir(text_dir):
        n = sum(1 for f in os.listdir(text_dir) if f.endswith(".xhtml"))
        if n:
            return n
    return sum(1 for f in os.listdir(book_dir) if f.endswith(".xhtml"))


def list_cached_books(container):
    meta = load_book_meta(container)
    books = []
    for bid in sorted(os.listdir(container.books_root)):
        book_dir = os.path.join(container.books_root, bid)
        if not os.path.isdir(book_dir):
            continue
        pages = _count_pages(book_dir)
        if pages == 0:
            continue
        title, author = meta.get(bid, (bid, ""))
        books.append({
            "book_id": bid,
            "title": title,
            "author": author,
            "pages_cached": pages,
            "book_dir": book_dir,
        })
    return books


def page_files(book_dir):
    """返回该书用于提取的 xhtml 文件目录与文件名列表。"""
    text_dir = os.path.join(book_dir, "Text")
    files = []
    if os.path.isdir(text_dir):
        files = [f for f in os.listdir(text_dir) if f.endswith(".xhtml")]
    if files:
        return text_dir, files
    files = [f for f in os.listdir(book_dir) if f.endswith(".xhtml")]
    return book_dir, files


if __name__ == "__main__":
    c = find_container()
    print(json.dumps({"found": bool(c), "vid": c.vid if c else None,
                      "books_root": c.books_root if c else None},
                     ensure_ascii=False, indent=2))
