# -*- coding: utf-8 -*-
"""UI-кит для Windows-версии: стили ttk и составные виджеты.

Все размеры проходят через px(): коэффициент S задаётся один раз при старте
из DPI экрана (или вручную), чтобы интерфейс не зависел от масштаба Windows.
"""
import tkinter as tk
from tkinter import ttk
from timecard_core import THEME as T

FONT = "Segoe UI"

# Коэффициент масштаба: 1.0 = 100% (96 dpi), 1.25 = 125%, 1.5 = 150%.
S = 1.0

# Базовые кегли при 100%. set_scale() пересчитывает их под фактический масштаб.
_BASE = {"H1": 18, "H2": 16, "BODY": 14, "BODY_B": 15, "SMALL": 11,
         "BIG_NUM": 24, "MONO": 12, "GIANT": 20}

F_H1 = (FONT, _BASE["H1"], "bold")
F_H2 = (FONT, _BASE["H2"], "bold")
F_BODY = (FONT, _BASE["BODY"])
F_BODY_B = (FONT, _BASE["BODY_B"], "bold")
F_SMALL = (FONT, _BASE["SMALL"])
F_BIG_NUM = (FONT, _BASE["BIG_NUM"], "bold")
F_MONO = ("Consolas", _BASE["MONO"])
F_GIANT = (FONT, _BASE["GIANT"], "bold")


def px(value):
    """Пиксели с учётом масштаба интерфейса."""
    return max(1, int(round(float(value) * S)))


def set_scale(scale):
    """Задаёт масштаб и пересчитывает все шрифты. Возвращает фактический S."""
    global S, F_H1, F_H2, F_BODY, F_BODY_B, F_SMALL, F_BIG_NUM, F_MONO, F_GIANT
    try:
        value = float(scale)
    except (TypeError, ValueError):
        value = 1.0
    S = max(0.6, min(2.5, value))
    F_H1 = (FONT, px(_BASE["H1"]), "bold")
    F_H2 = (FONT, px(_BASE["H2"]), "bold")
    F_BODY = (FONT, px(_BASE["BODY"]))
    F_BODY_B = (FONT, px(_BASE["BODY_B"]), "bold")
    F_SMALL = (FONT, px(_BASE["SMALL"]))
    F_BIG_NUM = (FONT, px(_BASE["BIG_NUM"]), "bold")
    F_MONO = ("Consolas", px(_BASE["MONO"]))
    F_GIANT = (FONT, px(_BASE["GIANT"]), "bold")
    return S


def install_styles(root):
    st = ttk.Style(root)
    try: st.theme_use("clam")
    except tk.TclError: pass
    root.configure(bg=T["bg"])

    st.configure(".", background=T["bg"], foreground=T["text"], font=F_BODY)
    st.configure("TFrame", background=T["bg"])
    st.configure("Card.TFrame", background=T["surface"], relief="flat")
    st.configure("Head.TFrame", background=T["accent"])
    st.configure("Alt.TFrame", background=T["surface_alt"])
    st.configure("TLabel", background=T["bg"], foreground=T["text"], font=F_BODY)
    st.configure("Card.TLabel", background=T["surface"], foreground=T["text"])
    st.configure("CardMuted.TLabel", background=T["surface"], foreground=T["text_muted"], font=F_SMALL)
    st.configure("H1.TLabel", background=T["accent"], foreground=T["white"], font=F_H1)
    st.configure("HSub.TLabel", background=T["accent"], foreground="#EAF3FB", font=F_SMALL)
    st.configure("H2.TLabel", background=T["surface"], foreground=T["accent_dark"], font=F_H2)
    st.configure("Big.TLabel", background=T["surface"], foreground=T["accent_dark"], font=F_BIG_NUM)
    st.configure("Money.TLabel", background=T["surface"], foreground=T["ok"], font=F_BIG_NUM)

    st.configure("TEntry", fieldbackground=T["white"], bordercolor=T["border"], lightcolor=T["border"], darkcolor=T["border"], insertcolor=T["text"], padding=px(6), font=F_BODY)
    st.map("TEntry", bordercolor=[("focus", T["accent"])])

    st.configure("TCheckbutton", background=T["surface"], foreground=T["text"], font=F_BODY_B, focuscolor=T["surface"])
    st.map("TCheckbutton", background=[("active", T["surface"])], indicatorcolor=[("selected", T["accent"]), ("!selected", T["white"])])

    st.configure("TCombobox", fieldbackground=T["white"], background=T["white"], bordercolor=T["border"], arrowcolor=T["accent_dark"], padding=px(6), font=F_BODY)

    st.configure("Accent.TButton", background=T["accent"], foreground=T["white"], font=F_BODY_B, borderwidth=0, focusthickness=0, padding=(px(16), px(10)))
    st.map("Accent.TButton", background=[("active", T["accent_dark"]), ("pressed", T["accent_dark"])])
    st.configure("Ghost.TButton", background=T["surface_alt"], foreground=T["text"], font=F_BODY, borderwidth=0, padding=(px(12), px(8)))
    st.map("Ghost.TButton", background=[("active", T["accent_light"])])
    st.configure("Nav.TButton", background=T["accent_dark"], foreground=T["white"], font=(FONT, px(14), "bold"), borderwidth=0, padding=(px(12), px(6)))
    st.map("Nav.TButton", background=[("active", "#33689F")])
    st.configure("Danger.TButton", background="#E7D3D1", foreground=T["danger"], font=F_BODY, borderwidth=0, padding=(px(12), px(8)))
    st.map("Danger.TButton", background=[("active", "#DDBDB9")])

    # Стили для цветных заголовков таблицы (ТЗ: цвета колонок)
    st.configure("H_Main.Treeview.Heading", foreground="#2f81f1", font=F_BODY_B)
    st.configure("H_Extra.Treeview.Heading", foreground="#d762de", font=F_BODY_B)
    st.configure("H_Bonus.Treeview.Heading", foreground="#59f2ed", font=F_BODY_B)
    st.configure("H_Penalty.Treeview.Heading", foreground="#cd142e", font=F_BODY_B)
    st.configure("H_Appr.Treeview.Heading", foreground="#249d07", font=F_BODY_B)

    st.configure("Treeview", background=T["white"], fieldbackground=T["white"], foreground=T["text"], rowheight=px(34), borderwidth=0, font=F_BODY)
    st.configure("Treeview.Heading", background=T["accent_light"], foreground=T["accent_dark"], font=F_BODY_B, relief="flat", padding=px(8))
    st.map("Treeview.Heading", background=[("active", T["accent_light"])])
    st.map("Treeview", background=[("selected", T["accent"])], foreground=[("selected", T["white"])])

    st.configure("TNotebook", background=T["bg"], borderwidth=0, tabmargins=(px(6), px(6), px(6), 0))
    st.configure("TNotebook.Tab", background=T["surface_alt"], foreground=T["text_muted"], font=F_BODY_B, padding=(px(24), px(10)), borderwidth=0)
    st.map("TNotebook.Tab", background=[("selected", T["surface"])], foreground=[("selected", T["accent_dark"])])
    st.configure("TSeparator", background=T["border"])
    return st

class Card(tk.Frame):
    def __init__(self, master, title=None, **kw):
        kw.setdefault("bg", T["surface"])
        kw.setdefault("highlightbackground", T["border"])
        kw.setdefault("highlightthickness", 1)
        kw.setdefault("bd", 0)
        super().__init__(master, **kw)
        self.body = self
        if title:
            head = tk.Frame(self, bg=T["surface"])
            head.pack(fill="x", padx=px(16), pady=(px(14), 0))
            tk.Label(head, text=title, bg=T["surface"], fg=T["accent_dark"], font=F_H2, anchor="w").pack(side="left")
            tk.Frame(self, bg=T["accent_light"], height=px(2)).pack(fill="x", padx=px(16), pady=(px(8), px(10)))
            self.body = tk.Frame(self, bg=T["surface"])
            self.body.pack(fill="both", expand=True, padx=px(16), pady=(0, px(14)))

class Field(tk.Frame):
    def __init__(self, master, label, width=10, hint=None, on_change=None, justify="center", font=None):
        super().__init__(master, bg=T["surface"])
        tk.Label(self, text=label, bg=T["surface"], fg=T["text_muted"], font=F_SMALL, anchor="w").pack(anchor="w")
        self.var = tk.StringVar()
        self.entry = tk.Entry(self, textvariable=self.var, width=width, font=font or F_BODY, justify=justify,
                              bg=T["white"], fg=T["text"], relief="flat", highlightthickness=1,
                              highlightbackground=T["border"], highlightcolor=T["accent"], insertbackground=T["text"])
        self.entry.pack(fill="x", ipady=px(6), pady=(px(4), 0))
        if hint:
            tk.Label(self, text=hint, bg=T["surface"], fg=T["text_muted"], font=(FONT, px(9))).pack(anchor="w")
        if on_change:
            self.var.trace_add("write", lambda *a: on_change())
    def get(self): return self.var.get()
    def set(self, v): self.var.set("" if v is None else str(v))

class Toggle(tk.Frame):
    def __init__(self, master, text, command=None, bg=None):
        bg = bg or T["surface"]
        super().__init__(master, bg=bg)
        self.var = tk.BooleanVar(value=False)
        self.command = command
        self.cb = tk.Checkbutton(self, text="  " + text, variable=self.var, command=self._fire, bg=bg, fg=T["text"],
                                 activebackground=bg, activeforeground=T["accent_dark"], selectcolor=T["white"],
                                 font=F_BODY_B, anchor="w", highlightthickness=0, bd=0, cursor="hand2")
        self.cb.pack(anchor="w", fill="x")
    def _fire(self):
        if self.command: self.command()
    def get(self): return bool(self.var.get())
    def set(self, v): self.var.set(bool(v))

class StatTile(tk.Frame):
    def __init__(self, master, label, value="—", color=None, bg=None):
        bg = bg or T["surface_alt"]
        super().__init__(master, bg=bg, highlightbackground=T["border"], highlightthickness=1)
        tk.Label(self, text=label, bg=bg, fg=T["text_muted"], font=F_SMALL).pack(pady=(px(10), 0))
        self.value = tk.Label(self, text=value, bg=bg, fg=color or T["accent_dark"], font=(FONT, px(18), "bold"))
        self.value.pack(pady=(0, px(10)), padx=px(16))
    def set(self, text): self.value.config(text=text)

class ScrollFrame(tk.Frame):
    """Вертикально прокручиваемый контейнер: содержимое строить в .inner."""

    def __init__(self, master, bg=None):
        bg = bg or T["bg"]
        super().__init__(master, bg=bg)
        self.canvas = tk.Canvas(self, bg=bg, highlightthickness=0)
        self.vsb = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview)
        self.inner = tk.Frame(self.canvas, bg=bg)
        self.inner.bind("<Configure>",
                        lambda e: self.canvas.configure(
                            scrollregion=self.canvas.bbox("all")))
        self.canvas.configure(yscrollcommand=self.vsb.set)
        self.canvas.pack(side="left", fill="both", expand=True)
        self.vsb.pack(side="right", fill="y")
        self._win = self.canvas.create_window((0, 0), window=self.inner, anchor="nw")
        self.canvas.bind("<Configure>", self._on_canvas)
        for w in (self.canvas, self.inner):
            w.bind("<Enter>", lambda e: self.canvas.bind_all("<MouseWheel>", self._wheel))
            w.bind("<Leave>", lambda e: self.canvas.unbind_all("<MouseWheel>"))

    def _on_canvas(self, event):
        self.canvas.itemconfig(self._win, width=event.width)

    def _wheel(self, event):
        self.canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")


def toast(root, text, kind="ok"):
    colors = {"ok": T["ok"], "warn": T["warn"], "err": T["danger"]}
    win = tk.Toplevel(root)
    win.overrideredirect(True)
    win.attributes("-topmost", True)
    frame = tk.Frame(win, bg=colors.get(kind, T["ok"]), padx=px(20), pady=px(12))
    frame.pack()
    tk.Label(frame, text=text, bg=colors.get(kind, T["ok"]), fg="white", font=F_BODY_B).pack()
    root.update_idletasks()
    x = root.winfo_rootx() + root.winfo_width() - win.winfo_reqwidth() - px(40)
    y = root.winfo_rooty() + root.winfo_height() - win.winfo_reqheight() - px(40)
    win.geometry("+%d+%d" % (x, y))
    win.after(2500, win.destroy)
