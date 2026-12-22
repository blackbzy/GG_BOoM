"""Obsidian 风格桌面双栏笔记与 ToDo 浏览器（左侧目录树 + 右侧实时待办勾选 & Markdown 编辑）。"""

from __future__ import annotations

import os
import subprocess
import sys
import threading
import tkinter as tk
from tkinter import messagebox, simpledialog, ttk
from typing import Callable

from .vault_store import MarkdownVault

BG_MAIN = "#121A24"
BG_SIDE = "#16202B"
BG_CARD = "#1D2A38"
BG_INPUT = "#0E151E"
BORDER = "#2B3E52"
TEXT_MAIN = "#EDF2F7"
TEXT_MUTED = "#94A8BE"
ACCENT_SAGE = "#5EC29A"
ACCENT_AMBER = "#F0B464"
ACCENT_BLUE = "#6CA8F1"
ACCENT_RED = "#E67E7E"


class VaultExplorerWindow:
    """低阻力桌面笔记 + ToDo 双栏窗口：打开默认落到今日记录，兼容 Obsidian 文件结构。"""

    def __init__(
        self,
        vault: MarkdownVault,
        master: tk.Tk | None = None,
        on_sync: Callable[[], tuple[bool, str]] | None = None,
    ) -> None:
        self.vault = vault
        self._master = master
        self._on_sync = on_sync
        self._win: tk.Tk | tk.Toplevel | None = None
        self._current_path: str = ""
        self._dirty: bool = False
        self._tree_id_to_path: dict[str, str] = {}

    def open(self) -> None:
        if self._win is not None:
            try:
                if self._win.winfo_exists():
                    self._win.deiconify()
                    self._win.lift()
                    self._win.focus_force()
                    return
            except tk.TclError:
                pass

        standalone = self._master is None
        win: tk.Tk | tk.Toplevel = tk.Tk() if standalone else tk.Toplevel(self._master)
        self._win = win
        win.title("📂 Focus Vault · 每日记录 & ToDo（兼容 Obsidian）")
        win.configure(bg=BG_MAIN)

        w, h = 920, 620
        sw, sh = win.winfo_screenwidth(), win.winfo_screenheight()
        win.geometry(f"{w}x{h}+{(sw - w) // 2}+{(sh - h) // 2}")
        win.minsize(720, 480)

        # 顶部工具栏
        top = tk.Frame(win, bg=BG_SIDE, highlightbackground=BORDER, highlightthickness=1, padx=12, pady=8)
        top.pack(fill="x")

        tk.Label(top, text="📂 Focus Vault", font=("Microsoft YaHei UI", 11, "bold"), bg=BG_SIDE, fg=TEXT_MAIN).pack(side="left", padx=(0, 12))
        tk.Button(top, text="📅 今日记录", font=("Microsoft YaHei UI", 9, "bold"), bg=ACCENT_SAGE, fg="#0B1318", relief="flat", cursor="hand2", padx=10, pady=4, command=self._open_today).pack(side="left", padx=4)
        tk.Button(top, text="＋ 新建灵感", font=("Microsoft YaHei UI", 9), bg=BG_CARD, fg=TEXT_MAIN, relief="flat", cursor="hand2", padx=10, pady=4, command=self._new_note).pack(side="left", padx=4)
        tk.Button(top, text="📁 打开本地文件夹", font=("Microsoft YaHei UI", 9), bg=BG_CARD, fg=TEXT_MAIN, relief="flat", cursor="hand2", padx=10, pady=4, command=self._open_folder_in_os).pack(side="left", padx=4)

        self._status_lbl = tk.Label(top, text="已就绪", font=("Microsoft YaHei UI", 9), bg=BG_SIDE, fg=ACCENT_SAGE)
        self._status_lbl.pack(side="right", padx=(8, 0))

        if self._on_sync is not None:
            tk.Button(top, text="☁️ 同步云端", font=("Microsoft YaHei UI", 9, "bold"), bg=ACCENT_BLUE, fg="#0B1318", relief="flat", cursor="hand2", padx=10, pady=4, command=self._run_sync).pack(side="right", padx=4)

        # 主体双栏
        body = tk.PanedWindow(win, orient="horizontal", bg=BORDER, sashwidth=3, sashrelief="flat")
        body.pack(fill="both", expand=True)

        # 左侧文件树（仿 Obsidian）
        left = tk.Frame(body, bg=BG_SIDE, width=250)
        body.add(left, minsize=210)

        self._search_var = tk.StringVar()
        search_entry = tk.Entry(
            left,
            textvariable=self._search_var,
            font=("Microsoft YaHei UI", 9),
            bg=BG_INPUT,
            fg=TEXT_MAIN,
            insertbackground=TEXT_MAIN,
            relief="flat",
        )
        search_entry.pack(fill="x", padx=10, pady=(10, 8), ipady=5)
        search_entry.insert(0, "")
        self._search_var.trace_add("write", lambda *_: self._refresh_tree())

        style = ttk.Style(win)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure(
            "Vault.Treeview",
            background=BG_SIDE,
            foreground=TEXT_MAIN,
            fieldbackground=BG_SIDE,
            borderwidth=0,
            rowheight=26,
            font=("Microsoft YaHei UI", 9),
        )
        style.map("Vault.Treeview", background=[("selected", BG_CARD)], foreground=[("selected", ACCENT_SAGE)])

        self._tree = ttk.Treeview(left, show="tree", style="Vault.Treeview", selectmode="browse")
        self._tree.pack(fill="both", expand=True, padx=6, pady=(0, 8))
        self._tree.bind("<<TreeviewSelect>>", self._on_tree_select)

        # 右侧编辑与待办勾选区
        right = tk.Frame(body, bg=BG_MAIN)
        body.add(right, minsize=440)

        title_bar = tk.Frame(right, bg=BG_MAIN, padx=14, pady=10)
        title_bar.pack(fill="x")

        self._title_var = tk.StringVar()
        self._title_entry = tk.Entry(
            title_bar,
            textvariable=self._title_var,
            font=("Microsoft YaHei UI", 13, "bold"),
            bg=BG_INPUT,
            fg=TEXT_MAIN,
            insertbackground=TEXT_MAIN,
            relief="flat",
        )
        self._title_entry.pack(side="left", fill="x", expand=True, ipady=5, padx=(0, 8))
        self._title_entry.bind("<Return>", lambda _e: self._save_current(rename_if_changed=True))

        tk.Button(title_bar, text="💾 保存", font=("Microsoft YaHei UI", 9, "bold"), bg=ACCENT_SAGE, fg="#0B1318", relief="flat", cursor="hand2", padx=12, pady=5, command=lambda: self._save_current(rename_if_changed=True)).pack(side="left", padx=3)
        tk.Button(title_bar, text="删除", font=("Microsoft YaHei UI", 9), bg=BG_CARD, fg=ACCENT_RED, relief="flat", cursor="hand2", padx=10, pady=5, command=self._delete_current).pack(side="left", padx=3)

        # 快速新增一条 ToDo
        quick_bar = tk.Frame(right, bg=BG_MAIN, padx=14, pady=(0, 6))
        quick_bar.pack(fill="x")
        self._todo_var = tk.StringVar()
        todo_entry = tk.Entry(
            quick_bar,
            textvariable=self._todo_var,
            font=("Microsoft YaHei UI", 9),
            bg=BG_INPUT,
            fg=TEXT_MAIN,
            insertbackground=TEXT_MAIN,
            relief="flat",
        )
        todo_entry.pack(side="left", fill="x", expand=True, ipady=4, padx=(0, 8))
        todo_entry.bind("<Return>", lambda _e: self._add_quick_todo())
        tk.Button(quick_bar, text="＋ 记一条 ToDo", font=("Microsoft YaHei UI", 9), bg=BG_CARD, fg=ACCENT_AMBER, relief="flat", cursor="hand2", padx=10, pady=4, command=self._add_quick_todo).pack(side="left")

        # 当前文件中的待办复选框快捷条
        self._todo_strip = tk.Frame(right, bg=BG_MAIN, padx=14)
        self._todo_strip.pack(fill="x", pady=(0, 6))

        # Markdown 正文编辑器
        editor_wrap = tk.Frame(right, bg=BG_MAIN, padx=14, pady=(0, 12))
        editor_wrap.pack(fill="both", expand=True)

        self._editor = tk.Text(
            editor_wrap,
            font=("Microsoft YaHei UI", 10),
            bg=BG_INPUT,
            fg=TEXT_MAIN,
            insertbackground=TEXT_MAIN,
            relief="flat",
            wrap="word",
            padx=12,
            pady=10,
            undo=True,
        )
        self._editor.pack(side="left", fill="both", expand=True)
        self._editor.bind("<Control-s>", lambda _e: (self._save_current(rename_if_changed=True), "break")[1])
        self._editor.bind("<<Modified>>", self._on_editor_modified)

        win.protocol("WM_DELETE_WINDOW", self._on_close)

        today_rel = self.vault.ensure_today_note()
        self._refresh_tree()
        self._load_file(today_rel)

        if standalone:
            win.mainloop()

    def _set_status(self, text: str, color: str = ACCENT_SAGE) -> None:
        if self._win is not None:
            try:
                self._status_lbl.config(text=text, fg=color)
            except tk.TclError:
                pass

    def _refresh_tree(self) -> None:
        self._tree.delete(*self._tree.get_children())
        self._tree_id_to_path.clear()
        tree = self.vault.list_tree(query=self._search_var.get())
        selected_iid = None
        for folder, files in tree.items():
            f_iid = self._tree.insert("", "end", text=f"📁 {folder} ({len(files)})", open=True)
            for vf in files:
                icon = "📅" if folder == "每日记录" else ("✅" if folder == "待办清单" else "📝")
                iid = self._tree.insert(f_iid, "end", text=f"{icon} {vf.name}")
                self._tree_id_to_path[iid] = vf.path
                if vf.path == self._current_path:
                    selected_iid = iid
        if selected_iid:
            self._tree.selection_set(selected_iid)

    def _on_tree_select(self, _event=None) -> None:
        sel = self._tree.selection()
        if not sel:
            return
        path = self._tree_id_to_path.get(sel[0])
        if path and path != self._current_path:
            if self._dirty and self._current_path:
                self._save_current(rename_if_changed=False)
            self._load_file(path)

    def _load_file(self, rel_path: str) -> None:
        try:
            content, upd = self.vault.read_file(rel_path)
        except FileNotFoundError:
            return
        self._current_path = rel_path
        stem = rel_path.rsplit("/", 1)[-1].removesuffix(".md")
        self._title_var.set(stem)
        self._editor.delete("1.0", "end")
        self._editor.insert("1.0", content)
        self._editor.edit_modified(False)
        self._dirty = False
        self._render_todo_strip(content)
        self._set_status(f"{rel_path} · {upd}")

    def _render_todo_strip(self, content: str) -> None:
        for child in self._todo_strip.winfo_children():
            child.destroy()
        todos = self.vault.parse_todos(content)
        if not todos:
            return
        box = tk.Frame(self._todo_strip, bg=BG_CARD, highlightbackground=BORDER, highlightthickness=1, padx=10, pady=6)
        box.pack(fill="x")
        for item in todos[:8]:
            var = tk.BooleanVar(value=item["done"])
            cb = tk.Checkbutton(
                box,
                text=item["text"] or "（空待办）",
                variable=var,
                font=("Microsoft YaHei UI", 9, "overstrike" if item["done"] else "normal"),
                bg=BG_CARD,
                fg=TEXT_MUTED if item["done"] else TEXT_MAIN,
                selectcolor=BG_INPUT,
                activebackground=BG_CARD,
                activeforeground=TEXT_MAIN,
                anchor="w",
                cursor="hand2",
                command=lambda li=item["line_index"]: self._toggle_todo(li),
            )
            cb.pack(fill="x", anchor="w")

    def _toggle_todo(self, line_index: int) -> None:
        if not self._current_path:
            return
        if self._dirty:
            self._save_current(rename_if_changed=False)
        updated = self.vault.toggle_todo_line(self._current_path, line_index)
        self._load_file(self._current_path)
        self._render_todo_strip(updated)

    def _add_quick_todo(self) -> None:
        text = self._todo_var.get().strip()
        if not text:
            return
        if not self._current_path:
            self._current_path = self.vault.ensure_today_note()
        if self._dirty:
            self._save_current(rename_if_changed=False)
        self.vault.append_todo_item(self._current_path, text)
        self._todo_var.set("")
        self._load_file(self._current_path)
        self._set_status("✅ 已添加待办")

    def _on_editor_modified(self, _event=None) -> None:
        if self._editor.edit_modified():
            self._dirty = True
            self._editor.edit_modified(False)

    def _save_current(self, rename_if_changed: bool = False) -> None:
        if not self._current_path:
            return
        content = self._editor.get("1.0", "end-1c")
        self.vault.write_file(self._current_path, content)
        self._dirty = False

        cur_stem = self._current_path.rsplit("/", 1)[-1].removesuffix(".md")
        new_title = self._title_var.get().strip()
        if rename_if_changed and new_title and new_title != cur_stem:
            vf = self.vault.rename_file(self._current_path, new_title)
            self._current_path = vf.path
            self._title_var.set(vf.name)
            self._refresh_tree()

        self._render_todo_strip(content)
        self._set_status(f"💾 已保存：{self._current_path}")

    def _open_today(self) -> None:
        if self._dirty and self._current_path:
            self._save_current(rename_if_changed=False)
        rel = self.vault.ensure_today_note()
        self._refresh_tree()
        self._load_file(rel)

    def _new_note(self) -> None:
        if self._dirty and self._current_path:
            self._save_current(rename_if_changed=False)
        title = simpledialog.askstring("新建灵感笔记", "输入标题（自动生成 .md 文件）：", parent=self._win)
        if not title or not title.strip():
            return
        vf = self.vault.create_note_in_folder("灵感速记", title.strip())
        self._refresh_tree()
        self._load_file(vf.path)
        self._editor.focus_set()

    def _delete_current(self) -> None:
        if not self._current_path:
            return
        if not messagebox.askyesno("确认删除", f"确认删除 {self._current_path} ？", parent=self._win):
            return
        self.vault.delete_file(self._current_path)
        self._current_path = ""
        self._dirty = False
        rel = self.vault.ensure_today_note()
        self._refresh_tree()
        self._load_file(rel)

    def _open_folder_in_os(self) -> None:
        p = str(self.vault.root_dir)
        if sys.platform == "win32":
            os.startfile(p)  # type: ignore[attr-defined]
        else:
            subprocess.Popen(["xdg-open", p])

    def _run_sync(self) -> None:
        if not self._on_sync:
            return
        if self._dirty and self._current_path:
            self._save_current(rename_if_changed=False)
        self._set_status("☁️ 正在同步...", ACCENT_BLUE)

        def _worker() -> None:
            assert self._on_sync is not None
            ok, msg = self._on_sync()
            if self._win is not None:
                self._win.after(0, lambda: self._after_sync(ok, msg))

        threading.Thread(target=_worker, daemon=True).start()

    def _after_sync(self, ok: bool, msg: str) -> None:
        self._refresh_tree()
        if self._current_path:
            self._load_file(self._current_path)
        self._set_status(msg, ACCENT_SAGE if ok else ACCENT_RED)

    def _on_close(self) -> None:
        if self._dirty and self._current_path:
            self._save_current(rename_if_changed=False)
        if self._win is not None:
            self._win.destroy()
            self._win = None
