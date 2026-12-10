"""Tkinter 桌面面板：书库列表、逐书监听开关、逐书输出目录。

全部本地操作（文件对话框 / open 命令），不含任何网络调用。
"""
import os
import subprocess
import tkinter as tk
from tkinter import ttk, filedialog

COLUMNS = ("title", "author", "pages", "status", "watch", "out")
HEADERS = {"title": "书名", "author": "作者", "pages": "缓存页",
           "status": "状态", "watch": "监听", "out": "输出目录"}
WIDTHS = {"title": 280, "author": 160, "pages": 60,
          "status": 80, "watch": 50, "out": 380}


class AppUI:
    def __init__(self, root, engine, store):
        self.root = root
        self.engine = engine
        self.store = store
        root.title("微信读书 · 本地离线归档（运行期零网络）")
        root.geometry("1180x640")
        self._build()
        self.refresh()
        root.after(2000, self._refresh_loop)

    def _build(self):
        top = ttk.Frame(self.root, padding=(8, 8, 8, 4))
        top.pack(fill="x")
        ttk.Label(top, text="默认输出目录：").pack(side="left")
        self.default_dir_var = tk.StringVar(value=self.store.default_out_dir())
        ttk.Label(top, textvariable=self.default_dir_var).pack(side="left")
        ttk.Button(top, text="修改…", command=self._change_default).pack(side="left", padx=6)
        ttk.Button(top, text="重新扫描书库", command=self._rescan).pack(side="right")
        ttk.Label(top, text=f"容器 vid={self.engine.container.vid}"
                  ).pack(side="right", padx=10)

        self.tree = ttk.Treeview(self.root, columns=COLUMNS, show="headings",
                                 selectmode="browse")
        for c in COLUMNS:
            self.tree.heading(c, text=HEADERS[c])
            self.tree.column(c, width=WIDTHS[c], anchor="w")
        self.tree.pack(fill="both", expand=True, padx=8)

        bar = ttk.Frame(self.root, padding=8)
        bar.pack(fill="x")
        ttk.Button(bar, text="开始 / 停止监听", command=self._toggle_watch).pack(side="left")
        ttk.Button(bar, text="立即提取", command=self._extract_now).pack(side="left", padx=6)
        ttk.Button(bar, text="设置该书输出目录…", command=self._set_out_dir).pack(side="left")
        ttk.Button(bar, text="打开输出目录", command=self._open_out_dir).pack(side="left", padx=6)

        self.status_var = tk.StringVar(value="就绪")
        ttk.Label(self.root, textvariable=self.status_var, anchor="w",
                  padding=(8, 0, 8, 6)).pack(fill="x")

    # ---- helpers
    def _selected_book(self):
        sel = self.tree.selection()
        return sel[0] if sel else None

    def _set_status(self, text):
        self.status_var.set(text)

    # ---- actions
    def _toggle_watch(self):
        bid = self._selected_book()
        if not bid:
            self._set_status("请先在列表中选择一本书")
            return
        row = self.store.get_book(bid)
        new_watch = not row["watch"]
        self.store.set_watch(bid, new_watch)
        self._set_status(f"{'已开启' if new_watch else '已停止'}监听：《{row['title']}》")
        self.refresh()

    def _extract_now(self):
        bid = self._selected_book()
        if not bid:
            self._set_status("请先在列表中选择一本书")
            return
        if self.engine.is_busy(bid):
            self._set_status("该书正在提取中")
            return
        self.engine.extract_now(bid)
        self._set_status("已提交提取任务")
        self.refresh()

    def _set_out_dir(self):
        bid = self._selected_book()
        if not bid:
            self._set_status("请先在列表中选择一本书")
            return
        path = filedialog.askdirectory(title="选择该书的输出目录（取消则恢复默认）")
        self.store.set_out_dir(bid, path or None)
        self.refresh()
        self._set_status("输出目录已更新")

    def _change_default(self):
        path = filedialog.askdirectory(title="选择默认输出根目录")
        if path:
            self.store.set_default_out_dir(path)
            self.refresh()
            self._set_status("默认输出目录已更新")

    def _open_out_dir(self):
        bid = self._selected_book()
        if not bid:
            self._set_status("请先在列表中选择一本书")
            return
        path = self.store.book_out_dir(bid)
        os.makedirs(path, exist_ok=True)
        subprocess.Popen(["open", path])
        self._set_status(f"已打开：{path}")

    def _rescan(self):
        self.engine.scan_books()
        self.refresh()
        self._set_status("已重新扫描书库")

    # ---- refresh loop
    def _refresh_loop(self):
        try:
            self.refresh()
        finally:
            self.root.after(2000, self._refresh_loop)

    def refresh(self):
        books = {b["book_id"]: b for b in self.store.get_books()}
        existing = set(self.tree.get_children())
        for bid, b in books.items():
            values = (
                b["title"],
                b["author"],
                b["pages_cached"],
                self.store.status_text(b["status"])
                + ("…" if self.engine.is_busy(bid) else ""),
                "●" if b["watch"] else "○",
                b["out_dir"] or "（默认）",
            )
            if bid in existing:
                self.tree.item(bid, values=values)
            else:
                self.tree.insert("", "end", iid=bid, values=values)
        for bid in existing - set(books):
            self.tree.delete(bid)
        self.default_dir_var.set(self.store.default_out_dir())


def run_ui(engine, store):
    root = tk.Tk()
    AppUI(root, engine, store)
    root.mainloop()
