"""监听引擎：轮询已监听书籍的缓存目录，增量触发提取。

- 每 poll_interval 秒检查一次已监听书籍的 Text 目录签名（文件名/mtime/大小）
- 签名变化（新章节落地）即后台线程提取；提取中不重复触发
- 每 scan_interval 秒重新扫描书库（发现新书，仅登记不自动监听）
"""
import hashlib
import os
import threading
import time

from . import extractor, locator


class Engine:
    def __init__(self, container, store, poll_interval=5.0, scan_interval=60.0):
        self.container = container
        self.store = store
        self.poll_interval = poll_interval
        self.scan_interval = scan_interval
        self._lock = threading.RLock()
        self._busy = set()
        self._sig = {}
        self._stop = threading.Event()
        self._thread = None
        self._last_scan = 0.0

    def start(self):
        self.scan_books()
        self._thread = threading.Thread(
            target=self._loop, name="weread-watcher", daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()

    def scan_books(self):
        try:
            self.store.upsert_books(locator.list_cached_books(self.container))
        except Exception:
            pass
        self._last_scan = time.time()

    def extract_now(self, book_id):
        self._start_extract(book_id)

    def is_busy(self, book_id):
        with self._lock:
            return book_id in self._busy

    # ------------------------------------------------------------- internals

    def _dir_signature(self, book_id):
        book_dir = os.path.join(self.container.books_root, book_id)
        text_dir, files = locator.page_files(book_dir)
        h = hashlib.sha1()
        for f in sorted(files):
            try:
                st = os.stat(os.path.join(text_dir, f))
            except OSError:
                continue
            h.update(f"{f}|{st.st_mtime_ns}|{st.st_size};".encode())
        return h.hexdigest()

    def _loop(self):
        while not self._stop.wait(self.poll_interval):
            try:
                self._tick()
            except Exception:
                pass

    def _tick(self):
        if time.time() - self._last_scan > self.scan_interval:
            self.scan_books()
        for row in self.store.get_books():
            if not row.get("watch"):
                continue
            bid = row["book_id"]
            with self._lock:
                if bid in self._busy:
                    continue
            try:
                sig = self._dir_signature(bid)
            except OSError:
                continue
            if self._sig.get(bid) == sig:
                continue
            self._start_extract(bid, sig)

    def _start_extract(self, book_id, sig=None):
        with self._lock:
            if book_id in self._busy:
                return False
            self._busy.add(book_id)
        threading.Thread(target=self._run_extract, args=(book_id, sig),
                         name=f"extract-{book_id}", daemon=True).start()
        return True

    def _run_extract(self, book_id, sig):
        try:
            self.store.set_status(book_id, "running")
            row = self.store.get_book(book_id) or {}
            book = {
                "book_id": book_id,
                "book_dir": os.path.join(self.container.books_root, book_id),
                "title": row.get("title") or book_id,
                "author": row.get("author") or "",
            }
            out_dir = self.store.book_out_dir(book_id)
            stats = extractor.extract_book(self.container, book, out_dir)
            self.store.set_status(book_id, "done",
                                  pages_extracted=stats["pages"],
                                  error=None, touch_time=True)
            try:
                self._sig[book_id] = self._dir_signature(book_id)
            except OSError:
                pass
        except Exception as e:
            self.store.set_status(book_id, "error", error=str(e)[:300])
        finally:
            with self._lock:
                self._busy.discard(book_id)
