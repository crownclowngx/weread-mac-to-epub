"""单本书提取引擎：解密 WR721 → 解析 XHTML → 输出 Markdown + 本地图片。

- 逐文件按各自 header 密钥解密（支持同书新旧密钥并存）
- 图片仅从本地缓存复制/解密（MD5(URL) → SDWebImage 缓存；basename → 本地同名文件）
- 产物零 URL：文中一切网络地址替换为占位符，链接/脚本/CSS 全部丢弃
"""
import hashlib
import json
import os
import re
import time
from html.parser import HTMLParser
from urllib.parse import urlparse

from . import crypto, sanitize

HEADING_TAGS = {"h1": 2, "h2": 3, "h3": 4, "h4": 5, "h5": 5, "h6": 5}
BLOCK_TAGS = {"p", "li", "blockquote", "figcaption", "dd", "dt"}
SKIP_TAGS = {"script", "style", "head"}


def _natural_key(name: str):
    if name == "cover.xhtml":
        return (0,)
    if name == "copyright.xhtml":
        return (1,)
    parts = re.split(r"(\d+)", name)
    return (2,) + tuple(int(p) if p.isdigit() else p for p in parts)


class _BlockParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.blocks = []          # ("heading", level, text) / ("para", None, text) / ("img", None, src)
        self._buf = []
        self._kind = None
        self._level = None
        self._skip = 0

    def _flush(self):
        text = re.sub(r"\s+", " ", "".join(self._buf)).strip()
        if text:
            self.blocks.append((self._kind, self._level, text))
        self._buf = []
        self._kind = None
        self._level = None

    def handle_starttag(self, tag, attrs):
        if tag in SKIP_TAGS:
            self._skip += 1
            return
        if tag == "img":
            src = dict(attrs).get("src")
            if src:
                self.blocks.append(("img", None, src))
            return
        if tag in HEADING_TAGS or tag in BLOCK_TAGS:
            self._flush()
            self._kind = "heading" if tag in HEADING_TAGS else "para"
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
        if not self._skip and self._kind:
            self._buf.append(data)


def sanitize_name(name: str) -> str:
    return re.sub(r'[\\/:*?"<>|\s]+', "_", name).strip("_") or "book"


# 「注」角标等装饰图：无阅读价值，提取时跳过
_IGNORED_IMAGE_RE = re.compile(r"(?i)^note(@\d+x)?\.(png|jpe?g|gif|webp)$")


def is_ignored_image(src: str) -> bool:
    if re.match(r"^[a-z][a-z0-9+.-]*://", src, re.I):
        name = os.path.basename(urlparse(src).path)
    else:
        name = os.path.basename(src)
    return bool(_IGNORED_IMAGE_RE.match(name))


def _find_cached(md5_hex, book_dir, global_cache):
    dirs = [os.path.join(book_dir, "com.hackemist.SDWebImageCache.cachedImages"),
            global_cache]
    for d in dirs:
        if not d or not os.path.isdir(d):
            continue
        for f in os.listdir(d):
            if f.startswith(md5_hex):
                return os.path.join(d, f)
    return None


def _resolve_image(src, book_dir, text_dir, global_cache):
    """返回 (本地文件路径 或 None, 输出文件名)。绝不访问网络。"""
    if re.match(r"^[a-z][a-z0-9+.-]*://", src, re.I):
        md5_hex = hashlib.md5(src.encode()).hexdigest()
        local = _find_cached(md5_hex, book_dir, global_cache)
        if local:
            return local, md5_hex + (os.path.splitext(local)[1] or ".jpg")
        base = os.path.basename(urlparse(src).path)
        for d in (text_dir, book_dir, os.path.join(book_dir, "Images")):
            cand = os.path.join(d, base)
            if os.path.isfile(cand):
                return cand, base
        return None, None
    base = os.path.basename(src)
    for d in (text_dir, book_dir, os.path.join(book_dir, "Images")):
        cand = os.path.normpath(os.path.join(d, src))
        if os.path.isfile(cand):
            return cand, base
    return None, None


def _write_image(local_path, dst_path, vid, password_cache):
    raw = open(local_path, "rb").read()
    if crypto.is_wr721(raw):
        data = crypto.decrypt_container(raw, vid, password_cache)
    else:
        data = raw
    if not os.path.exists(dst_path):
        with open(dst_path, "wb") as f:
            f.write(data)


def extract_book(container, book, out_dir, status_cb=None):
    """提取一本书到 out_dir。返回统计 dict。"""
    def report(status):
        if status_cb:
            try:
                status_cb(status)
            except Exception:
                pass

    book_id = book["book_id"]
    book_dir = book["book_dir"]
    title = sanitize.scrub(book.get("title") or book_id)
    author = sanitize.scrub(book.get("author") or "")

    from . import locator
    text_dir, files = locator.page_files(book_dir)
    if not files:
        raise RuntimeError("没有可提取的 xhtml 文件（未缓存）")
    files.sort(key=_natural_key)

    out_dir = os.path.abspath(out_dir)
    img_dir = os.path.join(out_dir, "images")
    os.makedirs(img_dir, exist_ok=True)

    md_lines = [f"# {title}"]
    if author:
        md_lines.append(f"> 作者：{author}")
    md_lines.append("> 来源：微信读书本地缓存离线解密，仅供个人阅读备份。\n")

    password_cache = {}
    heading_seen = set()
    stats = {"pages": 0, "pages_failed": 0, "images_total": 0,
             "images_copied": 0, "images_missing": 0, "images_skipped": 0,
             "keys": 0}

    for idx, fname in enumerate(files):
        report(f"提取中 {idx + 1}/{len(files)}")
        try:
            raw = open(os.path.join(text_dir, fname), "rb").read()
            if crypto.is_wr721(raw):
                html = crypto.decrypt_container(raw, container.vid,
                                                password_cache).decode("utf-8", "replace")
            else:
                html = raw.decode("utf-8", "replace")
        except Exception:
            stats["pages_failed"] += 1
            continue
        stats["pages"] += 1

        parser = _BlockParser()
        try:
            parser.feed(html)
        except Exception:
            stats["pages_failed"] += 1
            continue

        for kind, level, payload in parser.blocks:
            if kind == "heading":
                text = sanitize.scrub(payload)
                if text and text not in heading_seen:
                    heading_seen.add(text)
                    md_lines.append(f"{'#' * level} {text}\n")
            elif kind == "para":
                text = sanitize.scrub(payload)
                if text:
                    md_lines.append(text + "\n")
            elif kind == "img":
                if is_ignored_image(payload):
                    stats["images_skipped"] += 1
                    continue
                stats["images_total"] += 1
                local, dst_name = _resolve_image(
                    payload, book_dir, text_dir, container.global_cache)
                if local and dst_name:
                    try:
                        _write_image(local, os.path.join(img_dir, dst_name),
                                     container.vid, password_cache)
                        stats["images_copied"] += 1
                        md_lines.append(f"![插图](images/{dst_name})\n")
                    except Exception:
                        stats["images_missing"] += 1
                    else:
                        continue
                else:
                    stats["images_missing"] += 1
                md_lines.append("<!-- 缺图：本地缓存未找到（未联网获取） -->\n")

    stats["keys"] = len(password_cache)

    md_text = "\n".join(md_lines)
    if sanitize.contains_url(md_text):
        md_text = sanitize.scrub(md_text)

    md_name = sanitize_name(title)
    md_path = os.path.join(out_dir, md_name + ".md")
    with open(md_path, "w", encoding="utf-8") as f:
        f.write(md_text)

    meta = {
        "book_id": book_id,
        "title": title,
        "author": author,
        "pages_cached": len(files),
        "pages_extracted": stats["pages"],
        "pages_failed": stats["pages_failed"],
        "encrypt_keys_used": stats["keys"],
        "images_total": stats["images_total"],
        "images_copied": stats["images_copied"],
        "images_missing": stats["images_missing"],
        "images_skipped": stats["images_skipped"],
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "markdown": md_path,
    }
    with open(os.path.join(out_dir, "meta.json"), "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False, indent=2)

    report("完成")
    return stats
