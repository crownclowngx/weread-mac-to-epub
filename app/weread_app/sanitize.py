"""URL 净化与审计：产物中不允许出现任何网络地址。"""
import re

PLACEHOLDER = "［链接已移除］"

_URL_RE = re.compile(r"(?i)\b(?:https?|ftp)://[^\s<>\"']+")
_WWW_RE = re.compile(r"(?i)\bwww\.[^\s<>\"']+")
_DATA_RE = re.compile(r"(?i)\bdata:[^\s<>\"']+")


def scrub(text: str) -> str:
    text = _URL_RE.sub(PLACEHOLDER, text)
    text = _WWW_RE.sub(PLACEHOLDER, text)
    return _DATA_RE.sub(PLACEHOLDER, text)


def contains_url(text: str) -> bool:
    return bool(_URL_RE.search(text) or _WWW_RE.search(text)
                or _DATA_RE.search(text))
