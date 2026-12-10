"""Markdown → EPUB3 构建器（纯标准库，零网络）。

输入为提取器生成的 Markdown（本地图片引用 images/xxx），输出同目录下的 .epub。
结构：mimetype / META-INF/container.xml / OEBPS(content.opf, nav.xhtml, toc.ncx,
style.css, title.xhtml, chap_XXX.xhtml, images/*)。
"""
import html as html_mod
import os
import re
import uuid
import zipfile
from datetime import datetime, timezone

from .extractor import is_ignored_image

_MEDIA_TYPES = {
    ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png",
    ".gif": "image/gif", ".webp": "image/webp", ".avif": "image/avif",
    ".svg": "image/svg+xml",
}

_HEADING_RE = re.compile(r"^(#{1,6})\s+(.*)$")
_IMAGE_RE = re.compile(r"^!\[([^\]]*)\]\(([^)]+)\)$")
_META_RE = re.compile(r"^>\s*(.*)$")

_CSS = """body { font-family: serif; line-height: 1.7; margin: 1em; }
h1, h2, h3, h4 { line-height: 1.3; }
p { text-indent: 2em; margin: 0.4em 0; }
p.meta, p.author { text-indent: 0; color: #666; }
div.image { text-align: center; margin: 1em 0; }
div.image img { max-width: 100%; }
h1.book-title { text-align: center; margin-top: 30%; font-size: 2em; }
"""


def _esc(text: str) -> str:
    return html_mod.escape(text, quote=False)


def _xhtml(title: str, body: str) -> str:
    return (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<!DOCTYPE html>\n'
        '<html xmlns="http://www.w3.org/1999/xhtml" xml:lang="zh" lang="zh">\n'
        f'<head><meta charset="utf-8"/><title>{_esc(title)}</title>'
        '<link rel="stylesheet" type="text/css" href="style.css"/></head>\n'
        f'<body>\n{body}\n</body>\n</html>\n'
    )


def _media_type(name: str) -> str:
    return _MEDIA_TYPES.get(os.path.splitext(name)[1].lower(), "application/octet-stream")


def _parse_markdown(text: str):
    """返回 (title, author, chapters)。

    chapters: [{'title': str|None, 'blocks': [('h', lvl, text)|('p', text)|('img', src)]}]
    """
    title = None
    author = ""
    chapters = []
    current = {"title": None, "blocks": []}

    def push_chapter():
        nonlocal current
        if current["title"] is not None or current["blocks"]:
            chapters.append(current)
        current = {"title": None, "blocks": []}

    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        m = _HEADING_RE.match(line)
        if m:
            level = len(m.group(1))
            heading = m.group(2).strip()
            if level == 1 and title is None:
                title = heading
                continue
            if level <= 2:
                push_chapter()
                current["title"] = heading
                current["blocks"].append(("h", level, heading))
            else:
                current["blocks"].append(("h", level, heading))
            continue
        m = _IMAGE_RE.match(line)
        if m:
            current["blocks"].append(("img", m.group(2).strip()))
            continue
        m = _META_RE.match(line)
        if m:
            meta = m.group(1).strip()
            am = re.match(r"^作者[：:]\s*(.+)$", meta)
            if am and not author:
                author = am.group(1).strip()
                continue
            if meta.startswith("来源"):
                continue
            current["blocks"].append(("p", meta))
            continue
        current["blocks"].append(("p", line))

    push_chapter()
    return title, author, chapters


def build_epub_from_markdown(md_path: str, epub_path: str = None,
                             title: str = None, author: str = None) -> dict:
    md_path = os.path.abspath(md_path)
    base_dir = os.path.dirname(md_path)
    text = open(md_path, encoding="utf-8").read()

    md_title, md_author, chapters = _parse_markdown(text)
    book_title = title or md_title or os.path.splitext(os.path.basename(md_path))[0]
    book_author = author or md_author or ""
    epub_path = epub_path or os.path.splitext(md_path)[0] + ".epub"

    book_uuid = "urn:uuid:" + str(uuid.uuid4())
    modified = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    # ---- 章节文件与图片收集
    docs = [("title.xhtml", book_title,
             f'<h1 class="book-title">{_esc(book_title)}</h1>\n'
             + (f'<p class="author">{_esc(book_author)}</p>' if book_author else ""))]
    images = {}
    toc = [("title.xhtml", book_title)]

    for idx, chap in enumerate(chapters, 1):
        name = f"chap_{idx:03d}.xhtml"
        parts = []
        for block in chap["blocks"]:
            if block[0] == "h":
                level = max(2, min(block[1], 6))
                parts.append(f"<h{level}>{_esc(block[2])}</h{level}>")
            elif block[0] == "p":
                parts.append(f"<p>{_esc(block[1])}</p>")
            elif block[0] == "img":
                src = block[1]
                if is_ignored_image(src):
                    continue  # 「注」角标等装饰图不入书
                if re.match(r"^[a-z][a-z0-9+.-]*://", src, re.I):
                    continue  # 零链接：跳过任何网络引用
                local = os.path.join(base_dir, src)
                if not os.path.isfile(local):
                    continue
                rel = src.replace(os.sep, "/")
                images[rel] = local
                parts.append(f'<div class="image"><img src="{_esc(rel)}" alt=""/></div>')
        if chap["title"]:
            chapter_title = chap["title"]
        elif idx == 1 and chapters[0]["title"] is None:
            chapter_title = "卷首"
        else:
            chapter_title = f"第 {idx} 节"
        body = "\n".join(parts) or f"<p>{_esc(chapter_title)}</p>"
        docs.append((name, chapter_title, body))
        toc.append((name, chapter_title))

    # ---- 组装 ZIP
    nav_items = "\n".join(
        f'<li><a href="{_esc(href)}">{_esc(label)}</a></li>' for href, label in toc)
    nav_xhtml = _xhtml("目录", (
        '<nav xmlns:epub="http://www.idpf.org/2007/ops" epub:type="toc" id="toc">'
        f"<h1>目录</h1><ol>{nav_items}</ol></nav>"))

    nav_points = "\n".join(
        f'<navPoint id="np{i}" playOrder="{i}">'
        f"<navLabel><text>{_esc(label)}</text></navLabel>"
        f'<content src="{_esc(href)}"/></navPoint>'
        for i, (href, label) in enumerate(toc, 1))
    ncx = (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1">\n'
        f'<head><meta name="dtb:uid" content="{book_uuid}"/></head>\n'
        f"<docTitle><text>{_esc(book_title)}</text></docTitle>\n"
        f"<navMap>{nav_points}</navMap>\n</ncx>\n")

    manifest = ['<item id="nav" href="nav.xhtml" '
                'media-type="application/xhtml+xml" properties="nav"/>',
                '<item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>',
                '<item id="css" href="style.css" media-type="text/css"/>']
    for i, (name, _, _) in enumerate(docs, 1):
        manifest.append(f'<item id="doc{i}" href="{name}" '
                        'media-type="application/xhtml+xml"/>')
    for i, rel in enumerate(sorted(images), 1):
        manifest.append(f'<item id="img{i}" href="{_esc(rel)}" '
                        f'media-type="{_media_type(rel)}"/>')
    spine = "".join(f'<itemref idref="doc{i}"/>' for i in range(1, len(docs) + 1))

    opf = (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<package xmlns="http://www.idpf.org/2007/opf" version="3.0" '
        'unique-identifier="uid">\n'
        '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">\n'
        f'<dc:identifier id="uid">{book_uuid}</dc:identifier>\n'
        f"<dc:title>{_esc(book_title)}</dc:title>\n"
        + (f"<dc:creator>{_esc(book_author)}</dc:creator>\n" if book_author else "")
        + '<dc:language>zh</dc:language>\n'
        f'<meta property="dcterms:modified">{modified}</meta>\n'
        "</metadata>\n"
        f"<manifest>{''.join(manifest)}</manifest>\n"
        f'<spine toc="ncx">{spine}</spine>\n</package>\n')

    container = (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<container version="1.0" '
        'xmlns="urn:oasis:names:tc:opendocument:xmlns:container">\n'
        "<rootfiles><rootfile full-path=\"OEBPS/content.opf\" "
        'media-type="application/oebps-package+xml"/></rootfiles>\n</container>\n')

    os.makedirs(os.path.dirname(epub_path) or ".", exist_ok=True)
    with zipfile.ZipFile(epub_path, "w") as zf:
        zf.writestr("mimetype", "application/epub+zip",
                    compress_type=zipfile.ZIP_STORED)
        zf.writestr("META-INF/container.xml", container,
                    compress_type=zipfile.ZIP_DEFLATED)
        zf.writestr("OEBPS/content.opf", opf, compress_type=zipfile.ZIP_DEFLATED)
        zf.writestr("OEBPS/style.css", _CSS, compress_type=zipfile.ZIP_DEFLATED)
        zf.writestr("OEBPS/nav.xhtml", nav_xhtml, compress_type=zipfile.ZIP_DEFLATED)
        zf.writestr("OEBPS/toc.ncx", ncx, compress_type=zipfile.ZIP_DEFLATED)
        for name, doc_title, body in docs:
            zf.writestr(f"OEBPS/{name}", _xhtml(doc_title, body),
                        compress_type=zipfile.ZIP_DEFLATED)
        for rel in sorted(images):
            with open(images[rel], "rb") as f:
                zf.writestr(f"OEBPS/{rel}", f.read(),
                            compress_type=zipfile.ZIP_DEFLATED)

    return {
        "epub": epub_path,
        "title": book_title,
        "chapters": len(chapters) + 1,
        "images": len(images),
        "size": os.path.getsize(epub_path),
    }


def find_markdowns(root: str):
    """扫描 root 下（一层子目录 + 根目录）的所有 .md 文件。"""
    results = []
    for entry in sorted(os.listdir(root)):
        path = os.path.join(root, entry)
        if os.path.isdir(path):
            for f in sorted(os.listdir(path)):
                if f.endswith(".md"):
                    results.append(os.path.join(path, f))
        elif entry.endswith(".md"):
            results.append(path)
    return results


def build_epubs_in_root(root: str, skip_fresh: bool = True):
    """批量为 root 下已导出的 Markdown 生成 EPUB（原目录就地生成）。"""
    results = []
    for md in find_markdowns(root):
        epub_path = os.path.splitext(md)[0] + ".epub"
        if (skip_fresh and os.path.isfile(epub_path)
                and os.path.getmtime(epub_path) >= os.path.getmtime(md)):
            results.append({"markdown": md, "epub": epub_path,
                            "skipped": "up-to-date"})
            continue
        results.append(build_epub_from_markdown(md, epub_path))
    return results


if __name__ == "__main__":
    import sys
    if len(sys.argv) < 2:
        print("usage: python3 -m weread_app.epub <book.md> [out.epub]")
        raise SystemExit(2)
    print(build_epub_from_markdown(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else None))
