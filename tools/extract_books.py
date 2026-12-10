#!/usr/bin/env python3
"""微信读书本地缓存离线提取器（零网络）

从 iPad 版微信读书的本地沙盒提取已缓存书籍的正文明文与插图：
1. 解密 WR721 加密的 Text/*.xhtml（AES-128-CBC，密钥由 vid + 书级 encryptKey 派生）
2. 解析 XHTML，输出 Markdown（标题/段落/列表/引用/图片）
3. 图片通过 MD5(URL) 映射到本地 SDWebImage 缓存文件并复制，绝不访问任何网络地址

用法:
  python3 extract_books.py --all                 # 提取全部有缓存正文的书
  python3 extract_books.py --book-id 3300172907
"""
import argparse, base64, hashlib, json, os, re, shutil, sqlite3, subprocess, sys, tempfile
from html.parser import HTMLParser
from urllib.parse import urlparse

def _find_container():
    """自动发现微信读书容器（UUID 会变化，按与 Books 目录并存的特征定位）。"""
    import glob
    for data in glob.glob(os.path.expanduser("~/Library/Containers/*/Data")):
        docs = os.path.join(data, "Documents")
        for db in glob.glob(os.path.join(docs, "WeReadDB_*.db")):
            m = re.search(r"WeReadDB_(\d+)\.db$", db)
            if not m:
                continue
            vid = m.group(1)
            books = os.path.join(data, "Library", vid, "Books")
            if os.path.isdir(books):
                return data, db, vid, books
    raise SystemExit("未找到微信读书本地容器（请先安装并登录微信读书）")


CONTAINER, DB_PATH, DEFAULT_VID, BOOKS_ROOT = _find_container()
GLOBAL_CACHE = os.path.join(CONTAINER, "Library", "Caches",
                            "com.hackemist.SDWebImageCache.default")

BLOCK_TAGS = {"p", "li", "blockquote", "figcaption", "dd", "dt"}
HEADING_TAGS = {"h1": 2, "h2": 3, "h3": 4, "h4": 5, "h5": 5, "h6": 5}
SKIP_TAGS = {"script", "style", "head"}


def aes128_cbc_decrypt(key: bytes, iv: bytes, data: bytes) -> bytes:
    p = subprocess.run(
        ["openssl", "enc", "-d", "-aes-128-cbc", "-K", key.hex(), "-iv", iv.hex()],
        input=data, capture_output=True, timeout=30)
    if p.returncode != 0:
        raise RuntimeError(f"openssl failed: {p.stderr.decode()[:200]}")
    return p.stdout


def derive_vid_key_iv(vid: str):
    padded = (vid.encode() * ((32 // len(vid)) + 1))[:32]
    return padded[:16], padded[16:32]


def strip_pkcs7(data: bytes) -> bytes:
    if data:
        n = data[-1]
        if 1 <= n <= 16 and data.endswith(bytes([n]) * n):
            return data[:-n]
    return data


def derive_password(encrypt_key_b64: str, vid: str) -> bytes:
    blob = base64.b64decode(encrypt_key_b64)
    vk, viv = derive_vid_key_iv(vid)
    return strip_pkcs7(aes128_cbc_decrypt(vk, viv, blob))


def file_key_from_password(pwd: bytes) -> bytes:
    if not pwd:
        raise RuntimeError("empty password")
    return (pwd * ((16 // len(pwd)) + 1))[:16]


def natural_key(name: str):
    if name == "cover.xhtml":
        return (0,)
    if name == "copyright.xhtml":
        return (1,)
    parts = re.split(r"(\d+)", name)
    return (2,) + tuple(int(p) if p.isdigit() else p for p in parts)


class BookHTMLParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.blocks = []          # (kind, level_or_None, text)
        self.images = []          # src
        self._buf = []
        self._block = None
        self._level = None
        self._skip = 0

    def _flush(self):
        text = re.sub(r"\s+", " ", "".join(self._buf)).strip()
        if text:
            self.blocks.append((self._block, self._level, text))
        self._buf = []
        self._block = None
        self._level = None

    def handle_starttag(self, tag, attrs):
        if tag in SKIP_TAGS:
            self._skip += 1
            return
        if tag == "img":
            src = dict(attrs).get("src")
            if src:
                self.images.append(src)
                self.blocks.append(("img", None, src))
            return
        if tag in HEADING_TAGS or tag in BLOCK_TAGS:
            self._flush()
            self._block = "heading" if tag in HEADING_TAGS else "para"
            self._level = HEADING_TAGS.get(tag)
        elif tag == "br":
            self._buf.append("\n")

    def handle_endtag(self, tag):
        if tag in SKIP_TAGS:
            self._skip = max(0, self._skip - 1)
            return
        if tag in HEADING_TAGS or tag in BLOCK_TAGS:
            self._flush()

    def handle_data(self, data):
        if self._skip:
            return
        if self._block:
            self._buf.append(data)


class KeyContext:
    def __init__(self, vid: str):
        self.vid = vid
        self._cache = {}

    def filekey_for_header(self, header: bytes):
        if header[:8] != b"WR721KEY":
            return None
        ekey = header[8:32].decode("ascii")
        if ekey not in self._cache:
            pwd = derive_password(ekey, self.vid)
            self._cache[ekey] = file_key_from_password(pwd)
        return self._cache[ekey]


def decrypt_xhtml(path: str, ctx: KeyContext) -> str:
    raw = open(path, "rb").read()
    fkey = ctx.filekey_for_header(raw[:32])
    if fkey is None:
        return raw.decode("utf-8", "replace")
    return aes128_cbc_decrypt(fkey, b"\0" * 16, raw[32:]).decode("utf-8", "replace")


def prepare_image_bytes(path: str, ctx: KeyContext) -> bytes:
    raw = open(path, "rb").read()
    fkey = ctx.filekey_for_header(raw[:32])
    if fkey is None:
        return raw
    return aes128_cbc_decrypt(fkey, b"\0" * 16, raw[32:])


def find_cached_image(md5_hex: str, book_dir: str, extra_dirs):
    for d in [os.path.join(book_dir, "com.hackemist.SDWebImageCache.cachedImages"),
              GLOBAL_CACHE] + list(extra_dirs):
        if not os.path.isdir(d):
            continue
        for f in os.listdir(d):
            if f.startswith(md5_hex):
                return os.path.join(d, f)
    return None


def read_book_meta(book_id: str, db_snapshot: str) -> dict:
    conn = sqlite3.connect(db_snapshot)
    try:
        row = conn.execute(
            "SELECT title, author FROM WRBook WHERE bookId=?", (book_id,)).fetchone()
        chaps = conn.execute(
            "SELECT chapterIdx, title FROM WRChapter WHERE bookId=? ORDER BY chapterIdx",
            (book_id,)).fetchall()
    finally:
        conn.close()
    title = row[0] if row and row[0] else book_id
    author = (row[1] if row else "") or ""
    return {"title": title, "author": author, "chapters": chaps}


def sanitize(name: str) -> str:
    return re.sub(r'[\\/:*?"<>|\s]+', "_", name).strip("_") or "book"


def extract_book(book_id: str, out_root: str, vid: str, db_snapshot: str) -> dict:
    book_dir = os.path.join(BOOKS_ROOT, book_id)
    text_dir = os.path.join(book_dir, "Text")
    files = sorted((f for f in os.listdir(text_dir) if f.endswith(".xhtml")),
                   key=natural_key)
    if not files:
        text_dir = book_dir
        files = sorted((f for f in os.listdir(text_dir) if f.endswith(".xhtml")),
                       key=natural_key)
    if not files:
        return {"bookId": book_id, "skipped": "no xhtml files"}

    ctx = KeyContext(vid)
    meta = read_book_meta(book_id, db_snapshot)
    title = meta["title"]
    out_dir = os.path.join(out_root, sanitize(title))
    img_dir = os.path.join(out_dir, "images")
    os.makedirs(img_dir, exist_ok=True)

    md = [f"# {title}"]
    if meta["author"]:
        md.append(f"> 作者：{meta['author']}")
    md.append(f"> 来源：微信读书本地缓存离线解密（bookId {book_id}）仅供个人阅读备份\n")

    images_total = images_copied = images_missing = 0
    heading_seen = set()
    pages = 0
    pages_failed = 0
    for fname in files:
        try:
            html = decrypt_xhtml(os.path.join(text_dir, fname), ctx)
        except Exception:
            pages_failed += 1
            continue
        pages += 1
        parser = BookHTMLParser()
        parser.feed(html)
        for kind, level, text_or_src in parser.blocks:
            if kind == "heading":
                if text_or_src in heading_seen:
                    continue
                heading_seen.add(text_or_src)
                md.append(f"{'#' * level} {text_or_src}\n")
            elif kind == "para":
                md.append(f"{text_or_src}\n")
            elif kind == "img":
                images_total += 1
                h = hashlib.md5(text_or_src.encode()).hexdigest()
                local = None
                dst_name = None
                if re.match(r"^[a-z]+://", text_or_src, re.I):
                    local = find_cached_image(h, book_dir, extra_dirs=[img_dir])
                    if local:
                        dst_name = h + (os.path.splitext(local)[1] or ".jpg")
                    else:
                        base = os.path.basename(urlparse(text_or_src).path)
                        for d in (text_dir, book_dir, os.path.join(book_dir, "Images")):
                            cand = os.path.join(d, base)
                            if os.path.isfile(cand):
                                local, dst_name = cand, base
                                break
                else:
                    base = os.path.basename(text_or_src)
                    for d in (text_dir, book_dir, os.path.join(book_dir, "Images")):
                        cand = os.path.normpath(os.path.join(d, text_or_src))
                        if os.path.isfile(cand):
                            local, dst_name = cand, base
                            break
                if local:
                    dst = os.path.join(img_dir, dst_name)
                    try:
                        if not os.path.exists(dst):
                            open(dst, "wb").write(prepare_image_bytes(local, ctx))
                        images_copied += 1
                        md.append(f"![插图](images/{dst_name})\n")
                    except Exception:
                        images_missing += 1
                        md.append(f"<!-- 缺图: 图片解密/复制失败 {dst_name}（未联网获取） -->\n")
                else:
                    images_missing += 1
                    md.append(f"<!-- 缺图: 本地缓存中没有 MD5={h} 的图片（未联网获取） -->\n")

    md_path = os.path.join(out_dir, sanitize(title) + ".md")
    open(md_path, "w", encoding="utf-8").write("\n".join(md))

    pdf_dst = None
    pdf_src = os.path.join(book_dir, f"{book_id}.pdf")
    if os.path.isfile(pdf_src) and open(pdf_src, "rb").read(4) == b"%PDF":
        pdf_dst = os.path.join(out_dir, sanitize(title) + ".pdf")
        shutil.copy2(pdf_src, pdf_dst)

    meta_out = {
        "bookId": book_id, "title": title, "author": meta["author"],
        "pages": pages, "pages_failed": pages_failed,
        "chapters_in_db": len(meta["chapters"]),
        "encrypt_keys_used": len(ctx._cache),
        "images_total": images_total, "images_copied": images_copied,
        "images_missing": images_missing, "markdown": md_path, "pdf": pdf_dst,
    }
    json.dump(meta_out, open(os.path.join(out_dir, "meta.json"), "w"),
              ensure_ascii=False, indent=2)
    return meta_out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--book-id", action="append", default=[])
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--out", default=os.path.join(os.path.dirname(__file__), "..", "books"))
    ap.add_argument("--vid", default=DEFAULT_VID)
    args = ap.parse_args()

    out_root = os.path.abspath(args.out)
    os.makedirs(out_root, exist_ok=True)

    tmpdir = tempfile.mkdtemp(prefix="weread_db_")
    db_snapshot = os.path.join(tmpdir, "wr.db")
    for suffix in ("", "-wal", "-shm"):
        src = DB_PATH + suffix
        if os.path.exists(src):
            shutil.copy2(src, db_snapshot + suffix)

    book_ids = args.book_id
    if args.all or not book_ids:
        book_ids = sorted(d for d in os.listdir(BOOKS_ROOT)
                          if os.path.isdir(os.path.join(BOOKS_ROOT, d, "Text")))

    results = []
    for bid in book_ids:
        try:
            r = extract_book(bid, out_root, args.vid, db_snapshot)
        except Exception as e:
            r = {"bookId": bid, "error": str(e)}
        results.append(r)
        print(json.dumps(r, ensure_ascii=False))
    shutil.rmtree(tmpdir, ignore_errors=True)


if __name__ == "__main__":
    main()
