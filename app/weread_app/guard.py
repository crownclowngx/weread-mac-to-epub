"""运行期零网络守卫：程序启动时安装，任何网络相关审计事件直接抛异常终止。

Python 的 sys.addaudithook 会覆盖标准库与 C 扩展的 socket 事件
（socket.__new__ / socket.connect / socket.getaddrinfo / urllib.Request 等），
即使代码被误改引入了网络调用，也无法真正发出请求——fail-closed。
"""
import sys

_BLOCKED_PREFIXES = ("socket.",)
_BLOCKED_EVENTS = frozenset({
    "urllib.Request",
    "http.client.connect",
    "ftplib.connect",
    "poplib.connect",
    "imaplib.open",
    "smtplib.connect",
    "telnetlib.Telnet.open",
})

_installed = False


class NetworkBlocked(RuntimeError):
    """网络访问在运行期被禁止。"""


def install() -> None:
    global _installed
    if _installed:
        return

    def hook(event, args):
        if event.startswith(_BLOCKED_PREFIXES) or event in _BLOCKED_EVENTS:
            raise NetworkBlocked(f"运行期禁止网络访问，已拦截审计事件: {event}")

    sys.addaudithook(hook)
    _installed = True


def verify_blocked() -> bool:
    """在已安装守卫的前提下，确认网络调用被拦截（不产生任何真实流量）。"""
    if not _installed:
        return False
    try:
        import socket
        socket.getaddrinfo("localhost", 80)
    except NetworkBlocked:
        return True
    except Exception:
        return False
    return False
