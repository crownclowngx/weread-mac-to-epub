"""应用状态库：监听开关、每本书输出目录、提取状态（SQLite，线程安全）。"""
import os
import sqlite3
import threading

APP_DIR = os.path.expanduser("~/Library/Application Support/WereadArchiver")
DEFAULT_OUT_DIR = os.path.expanduser("~/Documents/WereadLibrary")

_STATUS_TEXT = {
    "idle": "未提取",
    "running": "提取中",
    "done": "已提取",
    "error": "错误",
}


class Store:
    def __init__(self, path=None):
        os.makedirs(APP_DIR, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(
            path or os.path.join(APP_DIR, "state.db"), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.executescript("""
            CREATE TABLE IF NOT EXISTS config(
              key TEXT PRIMARY KEY, value TEXT);
            CREATE TABLE IF NOT EXISTS books(
              book_id TEXT PRIMARY KEY,
              title TEXT NOT NULL DEFAULT '',
              author TEXT NOT NULL DEFAULT '',
              pages_cached INTEGER NOT NULL DEFAULT 0,
              watch INTEGER NOT NULL DEFAULT 0,
              out_dir TEXT,
              status TEXT NOT NULL DEFAULT 'idle',
              pages_extracted INTEGER NOT NULL DEFAULT 0,
              last_error TEXT,
              last_extract_at REAL);
            """)
            self._conn.commit()

    # ---- config
    def get_config(self, key, default=None):
        with self._lock:
            row = self._conn.execute(
                "SELECT value FROM config WHERE key=?", (key,)).fetchone()
        return row["value"] if row else default

    def set_config(self, key, value):
        with self._lock:
            self._conn.execute(
                "INSERT INTO config(key, value) VALUES(?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, value))
            self._conn.commit()

    def default_out_dir(self):
        return self.get_config("default_out_dir") or DEFAULT_OUT_DIR

    def set_default_out_dir(self, path):
        self.set_config("default_out_dir", path)

    # ---- books
    def upsert_books(self, books):
        with self._lock:
            for b in books:
                self._conn.execute(
                    "INSERT INTO books(book_id, title, author, pages_cached) "
                    "VALUES(?,?,?,?) "
                    "ON CONFLICT(book_id) DO UPDATE SET "
                    "title=excluded.title, author=excluded.author, "
                    "pages_cached=excluded.pages_cached",
                    (b["book_id"], b["title"], b["author"], b["pages_cached"]))
            self._conn.commit()

    def get_books(self):
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM books ORDER BY title COLLATE NOCASE").fetchall()
        return [dict(r) for r in rows]

    def get_book(self, book_id):
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM books WHERE book_id=?", (book_id,)).fetchone()
        return dict(row) if row else None

    def set_watch(self, book_id, watch):
        with self._lock:
            self._conn.execute(
                "UPDATE books SET watch=? WHERE book_id=?",
                (1 if watch else 0, book_id))
            self._conn.commit()

    def set_out_dir(self, book_id, out_dir):
        with self._lock:
            self._conn.execute(
                "UPDATE books SET out_dir=? WHERE book_id=?",
                (out_dir, book_id))
            self._conn.commit()

    def book_out_dir(self, book_id):
        row = self.get_book(book_id)
        return (row or {}).get("out_dir") or self.default_out_dir()

    def set_status(self, book_id, status, pages_extracted=None, error=None,
                   touch_time=False):
        sets = ["status=?", "last_error=?"]
        args = [status, error]
        if pages_extracted is not None:
            sets.append("pages_extracted=?")
            args.append(pages_extracted)
        if touch_time:
            sets.append("last_extract_at=strftime('%s','now')")
        args.append(book_id)
        with self._lock:
            self._conn.execute(
                f"UPDATE books SET {', '.join(sets)} WHERE book_id=?", args)
            self._conn.commit()

    def status_text(self, status):
        return _STATUS_TEXT.get(status, status)
