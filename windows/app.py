# -- coding: utf-8 --
"""Табель — учёт рабочего времени и выплат. Windows (Tkinter). ВЕРСИЯ 2.0.19-account-guard."""
import os
import sys
import json
import copy
import queue
import random
import threading
import traceback
import tempfile
import datetime as dt
import tkinter as tk
from tkinter import ttk, messagebox, filedialog

HERE = os.path.dirname(os.path.abspath(__file__))
APP_VERSION = "2.0.19-account-guard"

for p in (HERE, os.path.join(HERE, "..", "core"), os.path.join(HERE, "core")):
    if os.path.isdir(p) and p not in sys.path:
        sys.path.insert(0, p)

from timecard_core import (THEME as T, DayEntry, Storage, Totals, WEEKDAYS_RU,
                            MONTHS_RU, parse_time, parse_duration, fmt_time, fmt_hm,
                            fmt_hm_short, fmt_money, week_start, week_range,
                            week_title, month_title, month_range)
import ui_kit as ui
from ui_kit import (Card, Field, Toggle, StatTile, ScrollFrame,
                    FONT, F_BODY, F_BODY_B, F_SMALL)
import reports
try:
    import charts
    CHARTS_AVAILABLE = True
except ImportError:
    CHARTS_AVAILABLE = False

try:
    from sync_client import SyncClient
    SYNC_AVAILABLE = True
except ImportError:
    SYNC_AVAILABLE = False

# Адрес и токен сервера не хранятся в репозитории.
# Порядок: sync_config.json в папке данных → переменные окружения → sync_secret.py,
# который создаётся при сборке из GitHub Secrets (tools/make_sync_secret.py).
try:
    from sync_config import load_sync_config, is_configured
    SYNC_API_URL, SYNC_API_TOKEN = load_sync_config()
except Exception:
    SYNC_API_URL, SYNC_API_TOKEN = "", ""
if not (SYNC_API_URL and SYNC_API_TOKEN):
    SYNC_AVAILABLE = False
APPROVED_COLOR = "#249d07"
POLL_MS = 30000
POLL_MS_BACKOFF = 60000
OUTBOX_MS = 60000
STATE_TIMEOUT_MS = 25000
QUEUE_MS = 100

WEEK_COLS = ("wd", "date", "time", "hours", "xtime", "xhours", "works",
             "pay", "xpay", "bonus", "pen", "total", "appr")
WEEK_TITLES = ("День", "Дата", "Время работы", "Кол-во часов", "Доп. время",
               "Доп. часы", "Объём и качество работ", "Оплата за день",
               "Доп. работы", "Премия", "Штраф", "Итого", "Одобрено")
_WEEK_WIDTHS_BASE = (40, 66, 104, 74, 92, 66, 300, 92, 84, 70, 74, 96, 84)
_HIST_WIDTHS_BASE = (84, 46, 110, 74, 70, 452, 110)
_HIST_WIDTHS_MGR_BASE = (84, 46, 110, 74, 452, 110)
WEEK_WIDTHS = _WEEK_WIDTHS_BASE
HIST_WIDTHS = _HIST_WIDTHS_BASE
HIST_WIDTHS_MGR = _HIST_WIDTHS_MGR_BASE
COL_COLORS = {"works": "#2f81f1", "xpay": "#d762de", "bonus": "#2f81f1",
              "pen": "#cd142e", "appr": "#249d07"}
WEEK_BOLD = (FONT, 14, "bold")
CHECK_FONT = (FONT, 18, "bold")

def _enable_dpi_awareness():
    """Сообщаем Windows, что окно само умеет масштабироваться.

    Без этого система растягивает окно как картинку: на 125–150% интерфейс
    выглядит крупным и мутным. Вызывать до создания Tk.
    """
    if sys.platform != "win32":
        return
    try:
        import ctypes
        try:
            # Per-monitor DPI aware v2 (Windows 10+)
            ctypes.windll.user32.SetProcessDpiAwarenessContext(-4)
            return
        except Exception:
            pass
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
            return
        except Exception:
            pass
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass


def _asset(name):
    bases = []
    if getattr(sys, "frozen", False):
        meipass = getattr(sys, "_MEIPASS", "")
        if meipass: bases.append(os.path.join(meipass, "assets"))
        bases.append(os.path.join(os.path.dirname(sys.executable), "assets"))
    bases.append(os.path.join(HERE, "assets"))
    for b in bases:
        p = os.path.join(b, name)
        if os.path.exists(p): return p
    return os.path.join(bases[0], name)

def _ensure_pdf_fonts():
    try:
        from reportlab.pdfbase import pdfmetrics
        from reportlab.pdfbase.ttfonts import TTFont
    except ImportError: return
    try:
        reg = pdfmetrics.getRegisteredFontNames()
        if "Tab" in reg: return
        regular = _asset("DejaVuSans.ttf")
        bold = _asset("DejaVuSans-Bold.ttf")
        if os.path.exists(regular): pdfmetrics.registerFont(TTFont("Tab", regular))
        if os.path.exists(bold): pdfmetrics.registerFont(TTFont("TabB", bold))
    except Exception: pass

def _parse_date_ru(text):
    s = str(text or "").strip()
    s = s.replace("/", ".").replace("-", ".").replace("   ", "  ")
    if not s: return None
    parts = s.split(".")
    if len(parts) != 3: return None
    if not all(p.isascii() and p.isdigit() for p in parts): return None
    d_s, m_s, y_s = parts
    if len(y_s) == 2: y_s = ("20" if int(y_s) < 70 else "19") + y_s
    if not (len(d_s) in (1, 2) and len(m_s) in (1, 2) and len(y_s) == 4): return None
    try: return dt.date(int(y_s), int(m_s), int(d_s))
    except ValueError: return None

def _fmt_date_ru(iso):
    try:
        d = dt.date.fromisoformat(str(iso))
        return "%02d.%02d.%d" % (d.day, d.month, d.year)
    except (TypeError, ValueError): return ""

def _f(text, default=0.0):
    try: return float(str(text).replace(",", ".").replace(" ", "").replace("\u20bd", ""))
    except (TypeError, ValueError): return default

def _num(v):
    v = float(v or 0)
    return str(int(v)) if abs(v - int(v)) < 1e-9 else ("%.2f" % v)

def _day_entry_from_dict(data):
    known = set(DayEntry.__dataclass_fields__.keys())
    clean = {k: v for k, v in data.items() if k in known}
    for k in ("lunch_on", "extra_on", "extra_use_fixed", "penalty_on"): clean.setdefault(k, False)
    clean.setdefault("approved_at", "")
    clean.setdefault("version", 1)
    clean.setdefault("sync_status", "synced")
    return DayEntry(**clean)

def _week_values(e):
    d = e.date_obj
    time_s = ("%s — %s" % (fmt_time(e.start), fmt_time(e.end))
              if e.start is not None and e.end is not None else "—")
    if e.lunch_on and e.lunch_min: time_s += "  (−%dм)" % e.lunch_min
    xt = ("%s — %s" % (fmt_time(e.extra_start), fmt_time(e.extra_end))
          if e.extra_on and e.extra_start is not None and e.extra_end is not None
          else ("сумма" if e.extra_on and e.extra_use_fixed else "—"))
    return (["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"][d.weekday()],
            "%02d.%02d" % (d.day, d.month), time_s,
            fmt_hm_short(e.work_min) if e.work_min else "—", xt,
            fmt_hm_short(e.extra_min) if e.extra_min else "—",
            (e.works.replace("\n", "  ") or "—"),
            fmt_money(e.day_pay) if e.day_pay else "—",
            fmt_money(e.extra_pay) if e.extra_pay else "—",
            fmt_money(e.bonus) if e.bonus else "—",
            fmt_money(e.penalty) if e.penalty else "—",
            fmt_money(e.total_pay) if e.total_pay else "—",
            "✓" if e.approved_at else ("■" if not e.is_empty else " "))

def _open_pdf(path, owner):
    """Открытие PDF в просмотрщике обычным запуском (НЕ тихая печать):
    защитник Foxit/Adobe не предупреждает о неподписанном exe."""
    try:
        os.startfile(path)
        ui.toast(owner, "PDF открыт: распечатайте из просмотрщика (Ctrl+P)")
    except Exception:
        ui.toast(owner, "Не удалось открыть PDF: " + path, "err")

class WeekTable(tk.Frame):
    def __init__(self, master, on_approve=None, on_open_day=None):
        super().__init__(master, bg=T["surface"], highlightbackground=T["border"], highlightthickness=1)
        self.on_approve = on_approve
        self.on_open_day = on_open_day
        self.head = tk.Frame(self, bg=T["accent_light"])
        self.head.pack(fill="x", side="top")
        body = tk.Frame(self, bg=T["white"])
        body.pack(fill="both", expand=True, side="top")
        body.rowconfigure(0, weight=1)
        body.columnconfigure(0, weight=1)
        self.canvas = tk.Canvas(body, bg=T["white"], highlightthickness=0)
        self.vsb = ttk.Scrollbar(body, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=self.vsb.set)
        self.canvas.grid(row=0, column=0, sticky="nsew")
        self.vsb.grid(row=0, column=1, sticky="ns")
        self.inner = tk.Frame(self.canvas, bg=T["white"])
        self._win = self.canvas.create_window((0, 0), window=self.inner, anchor="nw", width=sum(WEEK_WIDTHS))
        self.inner.bind("<Configure>", lambda e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas.bind("<MouseWheel>", self._wheel)
        self.canvas.bind("<Configure>", self._on_canvas_configure)
        self._base_total = sum(WEEK_WIDTHS)
        self._works_idx = WEEK_COLS.index("works")
        self._rows = []
        self._head_works = None
        self._layout_width = 0
        for i, (c, t, w) in enumerate(zip(WEEK_COLS, WEEK_TITLES, WEEK_WIDTHS)):
            lab = tk.Label(self.head, text=t, bg=T["accent_light"], fg=COL_COLORS.get(c, T["accent_dark"]),
                           font=WEEK_BOLD, wraplength=w - 6, justify="center", pady=4)
            lab.grid(row=0, column=i, sticky="nsew")
            self.head.grid_columnconfigure(i, minsize=w, weight=0)
            lab.bind("<MouseWheel>", self._wheel)
            if c == "works": self._head_works = lab

    def _wheel(self, event): self.canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")

    def _on_canvas_configure(self, event):
        width = max(event.width, self._base_total)
        if width == self._layout_width: return
        self._layout_width = width
        self.canvas.itemconfig(self._win, width=width)
        extra = width - self._base_total
        new_w = WEEK_WIDTHS[self._works_idx] + extra
        self.head.grid_columnconfigure(self._works_idx, minsize=new_w)
        if self._head_works is not None: self._head_works.config(wraplength=new_w - 6)
        for row, lab in self._rows:
            row.grid_columnconfigure(self._works_idx, minsize=new_w)
            lab.config(wraplength=new_w - 8)

    def clear(self):
        self._rows = []
        for w in self.inner.winfo_children(): w.destroy()

    def add_row(self, date_iso, values, bg="#FFFFFF", fg=T["text"],
                approved=None, clickable_approve=False, is_total=False):
        row = tk.Frame(self.inner, bg=bg)
        row.pack(fill="x")
        base_font = WEEK_BOLD if is_total else F_BODY
        appr_idx = WEEK_COLS.index("appr")
        works_lab = None
        for i, (c, w) in enumerate(zip(WEEK_COLS, WEEK_WIDTHS)):
            cell_fg, cell_font = fg, base_font
            if c == "appr":
                if approved is True: cell_fg, cell_font = APPROVED_COLOR, CHECK_FONT
                elif approved is False: cell_fg, cell_font = "#9AA7B2", (FONT, ui.px(16), "bold")
            wrap = (w - 8) if c in ("works", "time", "xtime") else 0
            lab = tk.Label(row, text=values[i], bg=bg, fg=cell_fg, font=cell_font, wraplength=wrap,
                           justify="left" if c == "works" else "center",
                           anchor="w" if c == "works" else "center", pady=3)
            lab.grid(row=0, column=i, sticky="nsew", padx=2)
            row.grid_columnconfigure(i, minsize=w, weight=0)
            lab.bind("<MouseWheel>", self._wheel)
            if c == "works": works_lab = lab
            if self.on_open_day and date_iso and not is_total:
                lab.bind("<Double-1>", lambda e, d=date_iso: self.on_open_day(d))
        row.bind("<MouseWheel>", self._wheel)
        if works_lab is not None:
            self._rows.append((row, works_lab))
            if self._layout_width > self._base_total:
                new_w = WEEK_WIDTHS[self._works_idx] + (self._layout_width - self._base_total)
                row.grid_columnconfigure(self._works_idx, minsize=new_w)
                works_lab.config(wraplength=new_w - 8)
        if clickable_approve and approved is False and self.on_approve:
            cell = row.grid_slaves(row=0, column=appr_idx)[0]
            cell.config(cursor="hand2")
            cell.bind("<Button-1>", lambda e, d=date_iso: self.on_approve(d))
        return row

# ------------------------------------------------------------------ диалоги
class RegDialog(tk.Toplevel):
    def __init__(self, app):
        super().__init__(app)
        self.app = app
        app._reg_dialog = self
        self.title("Первичная регистрация")
        self.resizable(False, False)
        self.transient(app)
        self.configure(bg=T["surface"])
        pad = tk.Frame(self, bg=T["surface"])
        pad.pack(fill="both", padx=18, pady=16)
        tk.Label(pad, text="Регистрация", bg=T["surface"], fg=T["accent_dark"], font=ui.F_H1).pack(anchor="w")
        tk.Label(pad, text="Выберите роль и укажите данные для создания аккаунта. Если аккаунт уже создавался ранее — используйте «Восстановить аккаунт».",
                 bg=T["surface"], fg=T["text_muted"], font=F_SMALL, wraplength=430, justify="left").pack(anchor="w", pady=(4, 10))
        self.role_var = tk.StringVar(value="employee")
        rf = tk.Frame(pad, bg=T["surface"])
        rf.pack(fill="x", pady=(0, 10))
        tk.Radiobutton(rf, text="Сотрудник", variable=self.role_var, value="employee", bg=T["surface"], font=F_BODY_B, anchor="w").pack(side="left", padx=(0, 24))
        tk.Radiobutton(rf, text="Руководитель", variable=self.role_var, value="manager", bg=T["surface"], font=F_BODY_B, anchor="w").pack(side="left")
        self.f_name = Field(pad, "Ф. И. О.", width=34, justify="left")
        self.f_name.pack(fill="x")
        self.f_birth = Field(pad, "Дата рождения", width=12, hint="ДД.ММ.ГГГГ")
        self.f_birth.pack(fill="x", pady=(8, 0))
        self.lbl_err = tk.Label(pad, text="", bg=T["surface"], fg=T["danger"], font=F_SMALL, wraplength=430, justify="left")
        self.lbl_err.pack(anchor="w", pady=(8, 0))
        row = tk.Frame(pad, bg=T["surface"])
        row.pack(fill="x", pady=(10, 0))
        self.btn_ok = ttk.Button(row, text="Зарегистрировать", style="Accent.TButton", command=self.submit)
        self.btn_ok.pack(side="left")
        ttk.Button(row, text="Позже", style="Ghost.TButton", command=self.destroy).pack(side="left", padx=(8, 0))
        row2 = tk.Frame(pad, bg=T["surface"])
        row2.pack(fill="x", pady=(8, 0))
        ttk.Button(row2, text="Восстановить аккаунт", style="Ghost.TButton", command=self.app.open_restore).pack(side="left")
        self.btn_unlink = ttk.Button(row2, text="Отвязать старый аккаунт от этого ПК", style="Danger.TButton", command=self.app.start_unlink)
        self.btn_unlink.pack(side="left", padx=(8, 0))
        self._refresh_unlink_state()
        self.protocol("WM_DELETE_WINDOW", self.destroy)

    def _refresh_unlink_state(self):
        # Кнопка активна, если есть креды ТЕКУЩЕЙ роли: отвязывать нужно именно её запись.
        role_id, role_tok = self.app._creds()
        state = "normal" if (role_id and role_tok) else "disabled"
        self.btn_unlink.config(state=state)

    def submit(self):
        name = self.f_name.get().strip()
        birth = _parse_date_ru(self.f_birth.get())
        if not name: return self.show_error("Укажите Ф. И. О.")
        if birth is None: return self.show_error("Дата рождения — в формате ДД.ММ.ГГГГ.")
        self.btn_ok.config(state="disabled")
        self.lbl_err.config(text="Отправка на сервер…", fg=T["text_muted"])
        role = self.role_var.get()
        if role == "manager":
            self.app.sync_client.send_async("create_manager", name, birth.isoformat(), callback=lambda r, n=name: self.app.sync_queue.put(("create_manager", r, n)))
        else:
            self.app.sync_client.send_async("create_account", name, birth.isoformat(), callback=lambda r, n=name: self.app.sync_queue.put(("create", r, n)))

    def show_error(self, text):
        if text == "device already registered":
            text = ("Этот компьютер уже привязан к аккаунту на сервере (сотрудник или руководитель). "
                    "Восстановите аккаунт (если он ваш) или нажмите «Отвязать старый аккаунт от этого ПК», "
                    "чтобы зарегистрировать новую роль. Повторная регистрация существующего работника запрещена сервером.")
        self.lbl_err.config(text=text, fg=T["danger"])
        self.btn_ok.config(state="normal")
        self._refresh_unlink_state()

    def destroy(self):
        if getattr(self.app, "_reg_dialog", None) is self: self.app._reg_dialog = None
        super().destroy()

class RestoreDialog(tk.Toplevel):
    def __init__(self, app):
        super().__init__(app)
        self.app = app
        app._restore_dialog = self
        self.title("Восстановление аккаунта")
        self.resizable(False, False)
        self.transient(app)
        self.configure(bg=T["surface"])
        pad = tk.Frame(self, bg=T["surface"])
        pad.pack(fill="both", padx=18, pady=16)
        tk.Label(pad, text="Перенос аккаунта на этот компьютер", bg=T["surface"], fg=T["accent_dark"], font=ui.F_H2).pack(anchor="w")
        tk.Label(pad, text="Укажите те же ФИО и дату рождения, что при регистрации. История дней и закрытые недели будут загружены с сервера. Внимание: старый компьютер будет отвязан от аккаунта.",
                 bg=T["surface"], fg=T["text_muted"], font=F_SMALL, wraplength=420, justify="left").pack(anchor="w", pady=(4, 10))
        self.f_name = Field(pad, "Ф. И. О. работника", width=34, justify="left")
        self.f_name.set(app.db.get("employee", ""))
        self.f_name.pack(fill="x")
        self.f_birth = Field(pad, "Дата рождения", width=12, hint="ДД.ММ.ГГГГ")
        self.f_birth.pack(fill="x", pady=(8, 0))
        self.lbl_err = tk.Label(pad, text="", bg=T["surface"], fg=T["danger"], font=F_SMALL, wraplength=420, justify="left")
        self.lbl_err.pack(anchor="w", pady=(8, 0))
        row = tk.Frame(pad, bg=T["surface"])
        row.pack(fill="x", pady=(10, 0))
        self.btn_ok = ttk.Button(row, text="Восстановить", style="Accent.TButton", command=self.submit)
        self.btn_ok.pack(side="left")
        ttk.Button(row, text="Отмена", style="Ghost.TButton", command=self.destroy).pack(side="left", padx=(8, 0))
        self.protocol("WM_DELETE_WINDOW", self.destroy)

    def submit(self):
        name = self.f_name.get().strip()
        birth = _parse_date_ru(self.f_birth.get())
        if not name: return self.show_error("Укажите Ф. И. О. работника.")
        if birth is None: return self.show_error("Дата рождения — в формате ДД.ММ.ГГГГ.")
        self.btn_ok.config(state="disabled")
        self.lbl_err.config(text="Запрос к серверу…", fg=T["text_muted"])
        self.app.sync_client.send_async("restore_account", name, birth.isoformat(), "windows", callback=lambda r, n=name: self.app.sync_queue.put(("restore", r, n)))

    def show_error(self, text):
        self.lbl_err.config(text=text, fg=T["danger"])
        self.btn_ok.config(state="normal")

    def destroy(self):
        if getattr(self.app, "_restore_dialog", None) is self: self.app._restore_dialog = None
        super().destroy()

class TokenDialog(tk.Toplevel):
    def __init__(self, app, token):
        super().__init__(app)
        self.token = token
        self.title("Токен сотрудника")
        self.resizable(False, False)
        self.transient(app)
        self.configure(bg=T["surface"])
        pad = tk.Frame(self, bg=T["surface"])
        pad.pack(fill="both", padx=18, pady=16)
        tk.Label(pad, text="Аккаунт создан. Токен сотрудника:", bg=T["surface"], fg=T["accent_dark"], font=ui.F_H2).pack(anchor="w")
        tk.Label(pad, text="Введите этот код на телефоне: «Настройки → Синхронизация с Windows → Привязать».",
                 bg=T["surface"], fg=T["text_muted"], font=F_SMALL, wraplength=420, justify="left").pack(anchor="w", pady=(4, 10))
        self.ent = tk.Entry(pad, font=("Consolas", ui.px(13)), justify="center", bg=T["white"], fg=T["text"], relief="flat",
                            highlightthickness=1, highlightbackground=T["border"], insertbackground=T["text"],
                            state="readonly", readonlybackground=T["white"])
        self.ent.pack(fill="x", ipady=7)
        self.ent.config(state="normal")
        self.ent.insert(0, token)
        self.ent.config(state="readonly")
        row = tk.Frame(pad, bg=T["surface"])
        row.pack(fill="x", pady=(12, 0))
        ttk.Button(row, text="Скопировать", style="Accent.TButton", command=self.copy).pack(side="left")
        ttk.Button(row, text="Закрыть", style="Ghost.TButton", command=self.destroy).pack(side="left", padx=(8, 0))

    def copy(self):
        self.clipboard_clear()
        self.clipboard_append(self.token)
        ui.toast(self.master, "Токен скопирован в буфер обмена")

class CreateEmployeeDialog(tk.Toplevel):
    def __init__(self, app):
        super().__init__(app)
        self.app = app
        app._create_emp_dialog = self
        self.title("Добавить сотрудника")
        self.resizable(False, False)
        self.transient(app)
        self.configure(bg=T["surface"])
        pad = tk.Frame(self, bg=T["surface"])
        pad.pack(fill="both", padx=18, pady=16)
        tk.Label(pad, text="Новый сотрудник", bg=T["surface"], fg=T["accent_dark"], font=ui.F_H2).pack(anchor="w")
        self.f_name = Field(pad, "Ф. И. О. сотрудника", width=34, justify="left")
        self.f_name.pack(fill="x", pady=(10, 0))
        self.f_birth = Field(pad, "Дата рождения", width=12, hint="ДД.ММ.ГГГГ")
        self.f_birth.pack(fill="x", pady=(8, 0))
        self.var_attach = tk.BooleanVar(value=False)
        tk.Checkbutton(pad, text="Сотрудник уже регистрировался ранее — привязать его существующий аккаунт (история и телефон сохранятся)",
                       variable=self.var_attach, bg=T["surface"], activebackground=T["surface"], font=F_SMALL,
                       anchor="w", justify="left", wraplength=400, highlightthickness=0, bd=0).pack(anchor="w", pady=(8, 0))
        self.lbl_err = tk.Label(pad, text="", bg=T["surface"], fg=T["danger"], font=F_SMALL)
        self.lbl_err.pack(anchor="w", pady=(8, 0))
        row = tk.Frame(pad, bg=T["surface"])
        row.pack(fill="x", pady=(10, 0))
        self.btn_ok = ttk.Button(row, text="Создать", style="Accent.TButton", command=self.submit)
        self.btn_ok.pack(side="left")
        ttk.Button(row, text="Отмена", style="Ghost.TButton", command=self.destroy).pack(side="left", padx=(8, 0))

    def submit(self, force_transfer=False):
        name = self.f_name.get().strip()
        birth = _parse_date_ru(self.f_birth.get())
        if not name or birth is None:
            return self.lbl_err.config(text="Заполните ФИО и дату рождения (ДД.ММ.ГГГГ)", fg=T["danger"])
        self.btn_ok.config(state="disabled")
        self.lbl_err.config(text="Отправка на сервер…", fg=T["text_muted"])
        mgr_id = self.app.db.get("manager_id", "")
        mgr_tok = self.app.db.get("manager_token", "")
        self.transfer_requested = bool(force_transfer)
        if self.var_attach.get():
            if force_transfer:
                self.app.sync_client.send_async("transfer_employee", mgr_id, mgr_tok, name, birth.isoformat(), callback=lambda r, n=name: self.app.sync_queue.put(("attach_emp", r, n)))
            else:
                self.app.sync_client.send_async("attach_employee", mgr_id, mgr_tok, name, birth.isoformat(), callback=lambda r, n=name: self.app.sync_queue.put(("attach_emp", r, n)))
        else:
            self.app.sync_client.send_async("create_employee", mgr_id, mgr_tok, name, birth.isoformat(), callback=lambda r, n=name: self.app.sync_queue.put(("create_emp", r, n)))

# ------------------------------------------------------------------ приложение
class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Табель 2.0 — учёт рабочего времени и выплат")
        self.configure(bg=T["bg"])
        try: self.iconbitmap(_asset("icon.ico"))
        except Exception: pass

        self.db = Storage()
        self.current = dt.date.today()
        self._loading = False
        self._locked = False
        self._reg_dialog = None
        self._restore_dialog = None
        self._employee_view = None
        self._sync_last_error = ""
        self._after_poll = None
        self._after_queue = None
        self.manager_root = None
        self.sync_queue = queue.Queue()
        self.sync_client = None
        self._chart_mode = "week"
        self._list_cache = {"active": {"ts": 0, "result": None}, "archived": {"ts": 0, "result": None}}
        # Защита длинных запросов от конкуренции с опросом очереди
        self._net_in_flight = False
        self._net_in_flight_since = 0.0
        self._poll_delay = POLL_MS

        if SYNC_AVAILABLE:
            dev_file = os.path.join(os.path.dirname(self.db.path), "device_id.txt")
            self.sync_client = SyncClient(SYNC_API_URL, SYNC_API_TOKEN, dev_file)
            emp_id, emp_tok = self._creds()
            if emp_id and emp_tok: self.sync_client.set_credentials(emp_id, emp_tok)
        self.sync_stats = {"polls": 0, "items": 0, "applied": 0, "skipped": 0}
        self._sync_last_poll = "ещё не было"
        self.sync_log_path = os.path.join(os.path.dirname(self.db.path), "sync_log.txt")
        self._list_disk_path = os.path.join(os.path.dirname(self.db.path), "list_cache.json")
        dev = self.sync_client.device_id[:8] + "…" if self.sync_client else "-"
        self._log_sync("start", "приложение запущено; версия %s; устройство=%s; регистрация=%s"
                       % (APP_VERSION, dev, "да" if self._has_role_creds() else "нет"))

        # Масштаб интерфейса считаем до сборки виджетов: шрифты, отступы,
        # ширины колонок и размеры окна должны быть уже согласованы.
        self._apply_ui_scale()
        ui.install_styles(self)
        self.role = self.db.get("role", "employee")
        self._build_header()
        if self.role == "manager": self._build_manager_ui()
        else: self._build_employee_ui()
        self.load_date(self.current)
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.bind("<Control-s>", lambda e: self.save_day())
        self.bind("<Prior>", lambda e: self.shift_day(-1))
        self.bind("<Next>", lambda e: self.shift_day(1))
        self._after_queue = self.after(QUEUE_MS, self._queue_loop)
        self._after_poll = self.after(POLL_MS, self._poll_loop)
        self._outbox_busy = False
        self._outbox_after = None
        self._outbox_loop()
        if SYNC_AVAILABLE and not self._has_role_creds():
            self.after(600, self.open_registration)

    def _window_dpi(self):
        """Фактический DPI окна. winfo_fpixels на Windows часто возвращает 96
        даже при масштабе 125–150%, поэтому спрашиваем Windows напрямую."""
        if sys.platform == "win32":
            try:
                import ctypes
                dpi = ctypes.windll.user32.GetDpiForWindow(self.winfo_id())
                if dpi and int(dpi) > 0:
                    return float(dpi)
            except Exception:
                pass
            try:
                import ctypes
                dc = ctypes.windll.user32.GetDC(0)
                try:
                    dpi = ctypes.windll.gdi32.GetDeviceCaps(dc, 88)  # LOGPIXELSX
                finally:
                    ctypes.windll.user32.ReleaseDC(0, dc)
                if dpi and int(dpi) > 0:
                    return float(dpi)
            except Exception:
                pass
        try:
            return float(self.winfo_fpixels("1i"))
        except Exception:
            return 96.0

    def _resolve_ui_scale(self):
        """Приоритет: переменная окружения → сохранённый выбор → DPI системы."""
        env = os.environ.get("TABEL_UI_SCALE", "").strip()
        if env:
            try: return float(env.replace(",", "."))
            except ValueError: pass
        saved = str(self.db.get("ui_scale", "auto") or "auto")
        if saved != "auto":
            try: return float(saved.replace(",", "."))
            except ValueError: pass
        # Авто только уменьшает: на 125–150% DPI базовые кегли и так крупные.
        return max(0.7, min(1.0, self._window_dpi() / 96.0))

    def _apply_ui_scale(self):
        global FONT, F_H1, F_H2, F_BODY, F_BODY_B, F_SMALL, F_BIG_NUM, F_GIANT
        global WEEK_BOLD, CHECK_FONT, WEEK_WIDTHS, HIST_WIDTHS, HIST_WIDTHS_MGR
        self.ui_scale = ui.set_scale(self._resolve_ui_scale())
        for name in ("FONT", "F_H1", "F_H2", "F_BODY", "F_BODY_B", "F_SMALL",
                     "F_BIG_NUM", "F_GIANT"):
            globals()[name] = getattr(ui, name)
        WEEK_BOLD = (FONT, ui.px(14), "bold")
        CHECK_FONT = (FONT, ui.px(18), "bold")
        WEEK_WIDTHS = tuple(ui.px(v) for v in _WEEK_WIDTHS_BASE)
        HIST_WIDTHS = tuple(ui.px(v) for v in _HIST_WIDTHS_BASE)
        HIST_WIDTHS_MGR = tuple(ui.px(v) for v in _HIST_WIDTHS_MGR_BASE)

        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        w = min(max(ui.px(1180), 1100), int(sw * 0.94))
        h = min(max(ui.px(760), 700), int(sh * 0.90))
        w = max(ui.px(900), w)
        h = max(ui.px(600), h)
        self.geometry("%dx%d+%d+%d" % (w, h, max(0, (sw - w) // 2), max(0, (sh - h) // 2)))
        self.minsize(min(ui.px(1000), sw), min(ui.px(620), sh))
        self._fit_week_widths(w)
        self._log_sync("ui", "масштаб %.2f, окно %dx%d, экран %dx%d" % (self.ui_scale, w, h, sw, sh))

    def _fit_week_widths(self, win_w):
        """Сжимаем таблицу под ширину окна: сначала колонку работ, потом все."""
        global WEEK_WIDTHS
        cols = list(WEEK_WIDTHS)
        avail = max(int(win_w) - 40, ui.px(500))
        works_i = WEEK_COLS.index("works")
        total = sum(cols)
        if total > avail:
            room = max(0, cols[works_i] - ui.px(150))
            shrink = min(total - avail, room)
            cols[works_i] -= shrink
            total -= shrink
        if total > avail and total > 0:
            k = avail / float(total)
            cols = [max(ui.px(28), int(round(c * k))) for c in cols]
        WEEK_WIDTHS = tuple(cols)

    def open_scale_dialog(self):
        win = tk.Toplevel(self)
        win.title("Масштаб интерфейса")
        win.transient(self)
        win.resizable(False, False)
        win.configure(bg=T["surface"])
        pad = tk.Frame(win, bg=T["surface"])
        pad.pack(fill="both", padx=18, pady=16)
        tk.Label(pad, text="Масштаб интерфейса", bg=T["surface"], fg=T["accent_dark"],
                 font=ui.F_H2).pack(anchor="w")
        tk.Label(pad, text="«Авто» подстраивается под масштаб Windows, но не увеличивает "
                           "интерфейс выше 100%. Изменение применится после перезапуска.",
                 bg=T["surface"], fg=T["text_muted"], font=ui.F_SMALL,
                 wraplength=380, justify="left").pack(anchor="w", pady=(4, 10))
        var = tk.StringVar(value=str(self.db.get("ui_scale", "auto") or "auto"))
        for value, label in (("auto", "Авто (по DPI, не больше 100%)"), ("1", "100%"),
                             ("0.9", "90%"), ("0.8", "80%"), ("0.7", "70%")):
            tk.Radiobutton(pad, text=label, value=value, variable=var, bg=T["surface"],
                           fg=T["text"], activebackground=T["surface"], font=ui.F_BODY,
                           anchor="w", selectcolor=T["surface"]).pack(fill="x")

        def save():
            self.db.set("ui_scale", var.get())
            win.destroy()
            ui.toast(self, "Сохранено. Перезапустите программу, чтобы применить.")

        row = tk.Frame(pad, bg=T["surface"])
        row.pack(fill="x", pady=(10, 0))
        ttk.Button(row, text="Сохранить", style="Accent.TButton", command=save).pack(side="left")
        ttk.Button(row, text="Отмена", style="Ghost.TButton", command=win.destroy).pack(side="left", padx=(8, 0))

    def _employee_creds(self):
        return (self.db.get("employee_id", ""), self.db.get("employee_token", "") or self.db.get("secret_key", ""))

    def _creds(self):
        if self.db.get("role", "employee") == "manager":
            return self.db.get("manager_id", ""), self.db.get("manager_token", "")
        return self._employee_creds()

    def _has_role_creds(self):
        a, b = self._creds()
        return bool(a and b)

    def _log_sync(self, kind, text):
        try:
            with open(self.sync_log_path, "a", encoding="utf-8") as f:
                f.write("%s [%s] %s\n" % (dt.datetime.now().strftime("%d.%m.%Y %H:%M:%S"), kind, text))
        except Exception: pass

    # ------------------------------------------------ исходящая очередь записей
    def _employee_sync_ready(self):
        if not (SYNC_AVAILABLE and self.sync_client): return False
        if self.role != "employee": return False
        emp_id, emp_tok = self._employee_creds()
        return bool(emp_id and emp_tok)

    def _outbox_loop(self):
        self._outbox_after = None
        if not self.winfo_exists(): return
        try:
            if self._employee_sync_ready():
                self.kick_outbox(backfill=True)
        except Exception as ex:
            self._log_sync("outbox", "сбой планировщика отправки: %s" % ex)
        try: self._outbox_after = self.after(OUTBOX_MS, self._outbox_loop)
        except tk.TclError: self._outbox_after = None

    def kick_outbox(self, backfill=False):
        """Ставит накопленные дни в очередь и запускает отправку в фоне."""
        if not self._employee_sync_ready() or self._outbox_busy: return False
        emp_id, _ = self._employee_creds()
        if backfill:
            added = self.db.backfill_outbox(emp_id)
            if added:
                self._log_sync("outbox", "в очередь поставлено локальных дней: %d" % added)
        if not self.db.outbox_size():
            self._update_sync_panel()
            return False
        self._outbox_busy = True
        threading.Thread(target=self._outbox_worker, daemon=True).start()
        return True

    def _outbox_worker(self):
        try:
            res = self.sync_client.flush_outbox(self.db, log=self._log_sync)
        except Exception as ex:
            res = {"sent": 0, "retried": 0, "rejected": 0, "error": str(ex)}
        self.sync_queue.put(("outbox", res))

    def _on_outbox_result(self, result):
        self._outbox_busy = False
        sent = int(result.get("sent") or 0)
        rejected = int(result.get("rejected") or 0)
        if sent:
            self.refresh_week(); self.refresh_history()
        err = str(result.get("error") or "")
        self._sync_last_error = ("отправка: " + err) if err else ""
        if rejected:
            ui.toast(self, "Сервер отклонил %d записей — смотрите журнал синхронизации" % rejected, "err")
        self._update_sync_panel()

    # ------------------------------------------------ дисковый кэш списков
    def _save_list_disk(self, key, result):
        try:
            data = {}
            if os.path.exists(self._list_disk_path):
                with open(self._list_disk_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
            data[key] = {"ts": dt.datetime.now().timestamp(), "result": result}
            with open(self._list_disk_path, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False)
        except Exception: pass

    def _load_list_disk(self, key):
        try:
            with open(self._list_disk_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            rec = data.get(key) or {}
            res = rec.get("result") or None
            if res and res.get("ok"): return res
        except Exception: pass
        return None

    def _mark_flight(self):
        self._net_in_flight = True
        self._net_in_flight_since = dt.datetime.now().timestamp()

    def _clear_flight(self):
        self._net_in_flight = False

    def _poll_loop(self):
        self._after_poll = None
        if not self.winfo_exists(): return
        # Пока список/карточка сотрудника в полёте — опрос не стартует,
        # чтобы не конкурировать за глобальный лок Apps Script.
        if self._net_in_flight:
            if dt.datetime.now().timestamp() - self._net_in_flight_since > 45:
                self._net_in_flight = False
            else:
                self._after_poll = self.after(5000, self._poll_loop)
                return
        try:
            if self.sync_client and self._has_role_creds():
                self._log_sync("poll", "запрос очереди")
                self.sync_client.send_async("poll_commands", callback=lambda r: self.sync_queue.put(("poll", r)))
        except Exception as ex:
            self.sync_queue.put(("poll", {"ok": False, "error": str(ex)}))
        try: self._after_poll = self.after(self._poll_delay, self._poll_loop)
        except tk.TclError: self._after_poll = None

    def _poll_now(self):
        if not (SYNC_AVAILABLE and self.sync_client):
            ui.toast(self, "Синхронизация недоступна в этой сборке", "warn"); return
        if not self._has_role_creds():
            ui.toast(self, "Нет регистрации: опрос невозможен", "warn"); return
        if self._net_in_flight:
            ui.toast(self, "Идёт запрос к серверу, подождите…", "warn"); return
        self._mark_flight()
        self._log_sync("poll", "ручной опрос очереди")
        self.sync_client.send_async("poll_commands", callback=lambda r: self.sync_queue.put(("poll", r)))
        ui.toast(self, "Опрос сервера отправлен")

    def _queue_loop(self):
        if not self.winfo_exists(): return
        try:
            while True:
                event = self.sync_queue.get_nowait()
                kind, rest = event[0], event[1:]
                try:
                    if kind == "poll": self._handle_poll(rest[0])
                    elif kind == "create": self._on_create_result(rest[0], rest[1] if len(rest) > 1 else "")
                    elif kind == "create_manager": self._on_create_manager_result(rest[0], rest[1] if len(rest) > 1 else "")
                    elif kind == "create_emp": self._on_create_emp_result(rest[0], rest[1] if len(rest) > 1 else "")
                    elif kind == "attach_emp": self._on_attach_result(rest[0], rest[1] if len(rest) > 1 else "")
                    elif kind == "restore": self._on_restore_result(rest[0], rest[1] if len(rest) > 1 else "")
                    elif kind == "unlinked": self._on_unlinked(rest[0])
                    elif kind == "list_emp":
                        mr = self.manager_root
                        if mr is not None and mr.winfo_exists(): mr.apply_list(rest[0])
                        else: self._clear_flight()
                    elif kind == "list_arch":
                        mr = self.manager_root
                        if mr is not None and mr.winfo_exists(): mr.apply_archived_list(rest[0])
                        else: self._clear_flight()
                    elif kind == "archive_emp":
                        mr = self.manager_root
                        if mr is not None and mr.winfo_exists(): mr.on_archive_result(rest[0], rest[1] if len(rest) > 1 else "")
                        ev = self._employee_view
                        if ev is not None and ev.winfo_exists(): ev.on_archive_result(rest[0], rest[1] if len(rest) > 1 else "")
                    elif kind == "unarchive_emp":
                        mr = self.manager_root
                        if mr is not None and mr.winfo_exists(): mr.on_unarchive_result(rest[0], rest[1] if len(rest) > 1 else "")
                        ev = self._employee_view
                        if ev is not None and ev.winfo_exists(): ev.on_unarchive_result(rest[0], rest[1] if len(rest) > 1 else "")
                    elif kind == "emp_state":
                        ev = self._employee_view
                        if ev is not None and ev.winfo_exists(): ev.apply_state(rest[0])
                        else: self._clear_flight()
                    elif kind == "approve_emp":
                        ev = self._employee_view
                        if ev is not None and ev.winfo_exists():
                            ev.on_approve_result(rest[0], rest[1] if len(rest) > 1 else "",
                                                 rest[2] if len(rest) > 2 else "")
                    elif kind == "outbox":
                        self._on_outbox_result(rest[0])
                except Exception as ex:
                    self._sync_last_error = str(ex)
                    self._log_sync("error", "сбой обработки %s: %s" % (kind, ex))
        except queue.Empty: pass
        except Exception as ex: self._sync_last_error = str(ex)
        try: self._after_queue = self.after(QUEUE_MS, self._queue_loop)
        except tk.TclError: self._after_queue = None

    def _handle_poll(self, result):
        self.sync_stats["polls"] += 1
        self._sync_last_poll = dt.datetime.now().strftime("%H:%M:%S")
        self._clear_flight()
        if not result.get("ok"):
            err = str(result.get("error", ""))
            self._log_sync("poll", "ответ сервера: ошибка %s" % err)
            if err == "busy":
                # Сервер занят: ждём дольше и с разбросом, чтобы клиенты не били синхронно.
                base = POLL_MS_BACKOFF
                try:
                    if result.get("retry_after"):
                        base = max(base, int(float(result["retry_after"]) * 1000))
                except (TypeError, ValueError):
                    pass
                self._poll_delay = min(120000, base + random.randint(0, 3000))
            elif err in ("timeout", "no_connection"):
                self._poll_delay = min(120000, POLL_MS_BACKOFF + random.randint(0, 5000))
            if err not in ("no_connection", "timeout", "device not registered"): self._sync_last_error = err
            self._update_sync_panel()
            return
        self._poll_delay = POLL_MS
        self._sync_last_error = ""
        items = result.get("items", []) or []
        self.sync_stats["items"] += len(items)
        self._log_sync("poll", "ответ ok, команд в очереди: %d" % len(items))
        changed = False
        touch_current = False
        manager_news = 0
        for item in items:
            cmd = item.get("command")
            payload = item.get("payload") or {}
            # В журнал — только служебные поля: без имён, описаний работ и токенов.
            self._log_sync("item", "команда %s, дата/неделя %s"
                           % (cmd, payload.get("date") or payload.get("week_id") or "-"))
            try:
                if self.role == "manager":
                    if cmd in ("employee_day_updated", "employee_payment_received",
                               "employee_payment_updated"): manager_news += 1
                    continue
                if cmd == "day_updated":
                    if self._apply_day_updated(payload):
                        changed = True; self.sync_stats["applied"] += 1
                    else: self.sync_stats["skipped"] += 1
                    touch_current = touch_current or (payload.get("date") == self.current.isoformat())
                elif cmd == "day_approved":
                    if self._apply_day_approved(payload):
                        changed = True; self.sync_stats["applied"] += 1
                    else: self.sync_stats["skipped"] += 1
                    touch_current = touch_current or (payload.get("date") == self.current.isoformat())
                elif cmd in ("payment_date_entered", "payment_received"):
                    if self._apply_payment(payload):
                        changed = True; self.sync_stats["applied"] += 1
                    else: self.sync_stats["skipped"] += 1
                    touch_current = True
                else: self._log_sync("item", "команда %s не для этого режима, игнор" % cmd)
            except Exception as ex:
                self._sync_last_error = str(ex)
                self._log_sync("error", "сбой применения %s: %s" % (cmd, ex))
        if changed:
            if touch_current: self.load_date(self.current)
            self.refresh_week()
            self.refresh_history()
            ui.toast(self, "Получены обновления с сервера")
        if manager_news:
            ev = self._employee_view
            if ev is not None and ev.winfo_exists(): ev.request_state()
            else: ui.toast(self, "Обновления по сотрудникам: %d" % manager_news)
        self._update_sync_panel()

    def _apply_day_updated(self, payload):
        date = str(payload.get("date") or "").strip()
        entry = payload.get("entry") or {}
        try: version = int(payload.get("version") or 1)
        except (TypeError, ValueError): return False
        if not date or not isinstance(entry, dict) or not entry: return False
        local = self.db.load_day(date)
        local_version = 0 if local.is_empty else int(local.version or 1)
        if version <= local_version: return False
        data = dict(entry)
        data.pop("id", None)
        data["date"] = date
        data["version"] = version
        data["sync_status"] = "synced"
        for k in ("lunch_on", "extra_on", "extra_use_fixed", "penalty_on"): data.setdefault(k, False)
        data["approved_at"] = ""
        data.setdefault("rate", self.db.get_float("rate", 250))
        data.setdefault("extra_rate", self.db.get_float("extra_rate", 250))
        self.db.save_day(DayEntry(**data))
        return True

    def _apply_day_approved(self, payload):
        date = str(payload.get("date") or "").strip()
        if not date: return False
        local = self.db.load_day(date)
        if local.is_empty or local.approved_at: return False
        self.db.mark_approved(date)
        self._log_sync("day_approved", "применено date=%s" % date)
        return True

    def _apply_payment(self, payload):
        week = str(payload.get("week_id") or "").strip()
        pay_date = str(payload.get("payment_date") or "").strip()
        if not week: return False
        try: monday = dt.date.fromisoformat(week)
        except ValueError: return False
        if self.db.week_received(monday): return False
        if not pay_date: pay_date = self.db.received_on(monday) or dt.date.today().isoformat()
        self.db.set_received(monday, pay_date)
        return True

    def _reset_local_data_for_new_account(self, reason):
        """Перед регистрацией НОВОГО аккаунта убираем дни и очередь прежнего:
        иначе они уйдут на сервер под новым employee_id (так записи Ани
        оказались у Александры). Копия дней сохраняется в файл."""
        days = 0
        try: days = self.db.count_days()
        except Exception: pass
        pending = self.db.outbox_size()
        if days <= 0 and pending <= 0:
            return False
        path = os.path.join(os.path.dirname(self.db.path), "days-before-%s.json" % reason)
        try:
            self.db.export_days_backup(path)
        except Exception:
            path = ""
        self.db.wipe_account_data()
        self._log_sync("account", "новый аккаунт (%s): дней %d, очередь %d очищены; копия: %s"
                       % (reason, days, pending, path or "не создана"))
        return True

    def _on_create_result(self, result, name):
        dlg = self._reg_dialog
        if result.get("ok") and result.get("employee_id"):
            emp_id = str(result.get("employee_id", ""))
            emp_tok = str(result.get("employee_token", ""))
            self._reset_local_data_for_new_account("employee")
            self.db.set("role", "employee"); self.role = "employee"
            self.db.set("employee_id", emp_id); self.db.set("employee_token", emp_tok); self.db.set("secret_key", emp_tok)
            if name and not self.db.get("employee", ""): self.db.set("employee", name)
            if self.sync_client: self.sync_client.set_credentials(emp_id, emp_tok)
            self._log_sync("create", "аккаунт создан, employee_id=%s" % emp_id)
            if dlg is not None:
                try: dlg.destroy()
                except Exception: pass
            if self.manager_root is not None:
                self._build_employee_ui()
                self.load_date(self.current)
            self._update_sync_panel()
            TokenDialog(self, emp_tok)
        else:
            err = str(result.get("error", "неизвестная ошибка"))
            self._sync_last_error = err
            self._log_sync("create", "ошибка: %s" % err)
            if dlg is not None: dlg.show_error(err)
            else: ui.toast(self, "Регистрация не удалась: " + err, "err")

    def _on_create_manager_result(self, result, name):
        dlg = self._reg_dialog
        if result.get("ok") and result.get("manager_id"):
            mgr_id = str(result.get("manager_id", ""))
            mgr_tok = str(result.get("manager_token", ""))
            self._reset_local_data_for_new_account("manager")
            self.db.set("role", "manager"); self.role = "manager"
            self.db.set("manager_id", mgr_id); self.db.set("manager_token", mgr_tok)
            if name: self.db.set("employee", name)
            if self.sync_client: self.sync_client.set_credentials(mgr_id, mgr_tok)
            self._log_sync("create_manager", "руководитель создан, manager_id=%s" % mgr_id)
            if dlg is not None:
                try: dlg.destroy()
                except Exception: pass
            self._build_manager_ui()
            self._update_sync_panel()
            ui.toast(self, "Руководитель зарегистрирован")
        else:
            err = str(result.get("error", "неизвестная ошибка"))
            self._sync_last_error = err
            self._log_sync("create_manager", "ошибка: %s" % err)
            if dlg is not None: dlg.show_error(err)
            else: ui.toast(self, "Регистрация не удалась: " + err, "err")

    def _on_create_emp_result(self, result, name):
        if result.get("ok"):
            ui.toast(self, "Сотрудник %s создан" % name)
            mr = self.manager_root
            if mr is not None and mr.winfo_exists():
                mr.invalidate_cache()
                mr.refresh_list(force=True)
            tok = str(result.get("employee_token") or "")
            if tok: TokenDialog(self, tok)
        else:
            ui.toast(self, "Ошибка создания: %s" % result.get("error"), "err")

    def _on_attach_result(self, result, name):
        # Диалог «Добавить сотрудника» (не регистрация): ссылку он оставил в app._create_emp_dialog.
        dlg = getattr(self, "_create_emp_dialog", None)
        if dlg is not None and not dlg.winfo_exists():
            dlg = None
        # Сотрудник работает у другого руководителя — предлагаем перевод.
        if not result.get("ok") and result.get("status") == "attached_elsewhere":
            if dlg is not None and not getattr(dlg, "transfer_requested", False):
                dlg.btn_ok.config(state="normal")
                dlg.lbl_err.config(text="Сотрудник числится у другого руководителя.", fg=T["warn"])
                answer = messagebox.askyesno(
                    "Сотрудник у другого руководителя",
                    "Сотрудник %s уже работает у другого руководителя.\n\n"
                    "Перевести его к вам? Предыдущий руководитель потеряет доступ "
                    "к его записям. История дней и выплаты сохранятся, устройства "
                    "останутся привязанными." % name)
                if answer:
                    dlg.submit(force_transfer=True)
                    return
            if dlg is not None:
                dlg.btn_ok.config(state="normal")
                dlg.lbl_err.config(text="Перевод отменён: сотрудник остаётся у прежнего руководителя.", fg=T["danger"])
            ui.toast(self, "Сотрудник работает у другого руководителя — перевод отменён", "warn")
            return
        if result.get("ok"):
            status = result.get("status")
            if status == "already_attached":
                ui.toast(self, "Сотрудник %s уже был привязан к вам" % name, "warn")
            elif status == "transferred":
                ui.toast(self, "Сотрудник %s переведён к вам: история и устройства на месте" % name)
            else:
                ui.toast(self, "Сотрудник %s привязан: история и устройства на месте" % name)
            if dlg is not None:
                try: dlg.destroy()
                except Exception: pass
            self._create_emp_dialog = None
            mr = self.manager_root
            if mr is not None and mr.winfo_exists():
                mr.invalidate_cache()
                mr.refresh_list(force=True)
        else:
            err = str(result.get("error", "неизвестная ошибка"))
            self._sync_last_error = err
            if dlg is not None:
                dlg.lbl_err.config(text=err, fg=T["danger"])
                dlg.btn_ok.config(state="normal")
            else:
                ui.toast(self, "Ошибка привязки: %s" % err, "err")

    def _on_restore_result(self, result, name):
        dlg = self._restore_dialog
        if result.get("ok") and result.get("status") == "restored":
            self.db.set("role", "employee"); self.role = "employee"
            if name: self.db.set("employee", name)
            days, weeks = self._import_server_state(result)
            self._log_sync("restore", "импортировано дней=%d недель=%d" % (days, weeks))
            if dlg is not None:
                try: dlg.destroy()
                except Exception: pass
            if self.manager_root is not None: self._build_employee_ui()
            self.load_date(self.current)
            self.refresh_history()
            self.load_settings()
            self._update_sync_panel()
            ui.toast(self, "Аккаунт восстановлен: дней %d, недель %d" % (days, weeks))
        else:
            err = str(result.get("error", "неизвестная ошибка"))
            self._sync_last_error = err
            self._log_sync("restore", "ошибка: %s" % err)
            if dlg is not None: dlg.show_error("Ошибка сервера: " + err)
            else: ui.toast(self, "Восстановление не удалось: " + err, "err")

    def _import_server_state(self, result):
        emp_id = str(result.get("employee_id", ""))
        emp_tok = str(result.get("employee_token", ""))
        if emp_id: self.db.set("employee_id", emp_id)
        if emp_tok:
            self.db.set("employee_token", emp_tok)
            self.db.set("secret_key", emp_tok)
        if self.sync_client and emp_id and emp_tok: self.sync_client.set_credentials(emp_id, emp_tok)
        days_imported = 0
        for item in result.get("timesheet_state", []) or []:
            date = str(item.get("date") or "").strip()
            try: version = int(item.get("version") or 1)
            except (TypeError, ValueError): version = 1
            payload = item.get("payload") or {}
            entry_data = payload.get("entry") or {}
            if not date or not isinstance(entry_data, dict) or not entry_data: continue
            local = self.db.load_day(date)
            local_version = 0 if local.is_empty else int(local.version or 1)
            if local_version >= version:
                srv_approved = str(payload.get("approved_at") or "")
                if srv_approved and not local.is_empty and not local.approved_at:
                    self.db.mark_approved(date, srv_approved)
                    days_imported += 1
                continue
            data = dict(entry_data)
            data.pop("id", None)
            data["date"] = date
            data["version"] = version
            data["sync_status"] = "synced"
            for k in ("lunch_on", "extra_on", "extra_use_fixed", "penalty_on"): data.setdefault(k, False)
            data["approved_at"] = payload.get("approved_at") or local.approved_at or ""
            data.setdefault("rate", self.db.get_float("rate", 250))
            data.setdefault("extra_rate", self.db.get_float("extra_rate", 250))
            try:
                self.db.save_day(DayEntry(**data))
                days_imported += 1
            except Exception: continue
        weeks_imported = 0
        for item in result.get("payment_state", []) or []:
            week_id = str(item.get("week_id") or "").strip()
            payment_date = str(item.get("payment_date") or "").strip()
            confirmed = bool(item.get("payment_confirmed"))
            if not week_id or not confirmed or not payment_date: continue
            try: monday = dt.date.fromisoformat(week_id)
            except ValueError: continue
            if not self.db.week_received(monday):
                self.db.set_received(monday, payment_date)
                weeks_imported += 1
        return days_imported, weeks_imported

    def _on_unlinked(self, result):
        dlg = self._reg_dialog
        if result.get("ok") and result.get("status") == "unlinked":
            self._log_sync("unlink", "компьютер отвязан от старого аккаунта (роль: %s)" % self.role)
            # Недосланные команды старого аккаунта не должны уйти новому.
            self.db.clear_outbox()
            if dlg is not None and dlg.winfo_exists():
                dlg.lbl_err.config(text="Компьютер отвязан от старого аккаунта. Теперь можно регистрировать новую роль.", fg=APPROVED_COLOR)
                dlg.btn_ok.config(state="normal")
                dlg.btn_unlink.config(state="disabled")
            ui.toast(self, "Компьютер отвязан от старого аккаунта")
        elif result.get("ok") and result.get("status") == "not_linked":
            # Сервер ответил ok, но привязки у этой роли не было: ничего не снято.
            self._log_sync("unlink", "ответ not_linked: аккаунт текущей роли не привязан к этому ПК")
            if dlg is not None and dlg.winfo_exists():
                dlg.lbl_err.config(text="Этот аккаунт не привязан к данному ПК — отвязывать нечего. "
                                         "Если сервер снова скажет «компьютер уже привязан», "
                                         "привязка осталась у другой роли: обновите приложение.", fg=T["warn"])
                dlg.btn_ok.config(state="normal")
            ui.toast(self, "Аккаунт не был привязан к этому ПК — привязка не снята", "warn")
        else:
            err = str(result.get("error", "неизвестная ошибка"))
            self._log_sync("unlink", "ошибка: %s" % err)
            if dlg is not None and dlg.winfo_exists(): dlg.show_error("Отвязка не удалась: " + err)
            else: ui.toast(self, "Отвязка не удалась: " + err, "err")

    def start_unlink(self):
        # Отвязываем запись ТЕКУЩЕЙ роли: у руководителя это manager_id/manager_token,
        # иначе сервер снимет привязку не с той строки и регистрация останется заблокированной.
        role_id, role_tok = self._creds()
        if not (role_id and role_tok):
            ui.toast(self, "На этом ПК нет сохранённых данных старого аккаунта — используйте «Восстановить аккаунт»", "warn"); return
        self.sync_client.send_async("unlink_windows", role_id, role_tok, callback=lambda r: self.sync_queue.put(("unlinked", r)))

    def open_registration(self):
        if not (SYNC_AVAILABLE and self.sync_client): return
        if self._reg_dialog is not None:
            try: self._reg_dialog.lift(); return
            except Exception: self._reg_dialog = None
        RegDialog(self)

    def open_restore(self):
        if not (SYNC_AVAILABLE and self.sync_client):
            ui.toast(self, "Синхронизация недоступна в этой сборке", "warn"); return
        if self._restore_dialog is not None:
            try: self._restore_dialog.lift(); return
            except Exception: self._restore_dialog = None
        RestoreDialog(self)

    def show_token(self):
        tok = self.db.get("employee_token", "") or self.db.get("secret_key", "")
        if tok: TokenDialog(self, tok)
        else: messagebox.showinfo("Токен", "Токен ещё не получен: выполните регистрацию.")

    def _update_sync_panel(self):
        lbl_dev = getattr(self, "lbl_dev", None)
        lbl_reg = getattr(self, "lbl_reg", None)
        if lbl_dev is None or lbl_reg is None: return
        if not (SYNC_AVAILABLE and self.sync_client):
            lbl_dev.config(text="")
            if not (SYNC_API_URL and SYNC_API_TOKEN):
                lbl_reg.config(text="Сервер не настроен: нет адреса и токена. "
                                    "Файл sync_config.json в папке данных приложения.",
                               fg=T["warn"])
            else:
                lbl_reg.config(text="Синхронизация недоступна в этой сборке", fg=T["text_muted"])
            return
        lbl_dev.config(text="ID устройства: " + self.sync_client.device_id)
        emp_id, _ = self._creds()
        role_txt = "руководитель" if self.role == "manager" else "сотрудник"
        if emp_id:
            lbl_reg.config(text="Статус: зарегистрирован (%s, id %s…)" % (role_txt, emp_id[:8]), fg=APPROVED_COLOR)
        else:
            lbl_reg.config(text="Статус: не зарегистрирован — выполните первичную регистрацию", fg=T["warn"])
        if self._sync_last_error:
            lbl_reg.config(text=lbl_reg.cget("text") + "  •  ошибка связи: " + self._sync_last_error)
        stat = getattr(self, "lbl_sync_stat", None)
        if stat is not None:
            s = self.sync_stats
            stat.config(text="Последний опрос: %s  •  опросов: %d  •  команд получено: %d  •  применено: %d  •  пропущено: %d\nЖурнал синхронизации: %s"
                        % (self._sync_last_poll, s["polls"], s["items"], s["applied"], s["skipped"], self.sync_log_path))
        lbl_out = getattr(self, "lbl_outbox", None)
        if lbl_out is not None and self.role == "employee":
            left = self.db.outbox_size()
            if left:
                lbl_out.config(text="Ждёт отправки на сервер: %d %s" % (left, "запись" if left == 1 else "записей"),
                               fg=T["warn"])
            else:
                lbl_out.config(text="Все записи отправлены на сервер", fg=APPROVED_COLOR)

    def send_all_days(self):
        if not self._employee_sync_ready():
            ui.toast(self, "Нет регистрации сотрудника — отправка невозможна", "warn"); return
        if self._outbox_busy:
            ui.toast(self, "Отправка уже идёт, подождите…"); return
        added = self.db.backfill_outbox(self.db.get("employee_id", ""))
        started = self.kick_outbox()
        if started:
            ui.toast(self, "Отправка запущена: %d записей" % max(added, self.db.outbox_size()))
        else:
            ui.toast(self, "Все записи уже отправлены")

    def clear_local_days(self):
        """Очистка локальных записей без смены аккаунта (например, если на ПК
        остались дни предыдущего сотрудника). Сервер и учётная запись не трогаются."""
        if not messagebox.askyesno(
                "Очистить записи на этом ПК",
                "Удалить все записи с этого компьютера?\n\n"
                "Будет сохранена резервная копия в папке данных. "
                "Учётная запись и данные на сервере не изменятся."):
            return
        path = os.path.join(os.path.dirname(self.db.path), "days-manual-clear.json")
        try:
            self.db.export_days_backup(path)
        except Exception:
            path = ""
        days = self.db.count_days()
        self.db.wipe_account_data()
        self._log_sync("account", "локальные записи очищены вручную: дней %d, копия %s"
                       % (days, path or "не создана"))
        self.refresh_week(); self.refresh_history(); self.load_date(self.current)
        ui.toast(self, "Записи на этом ПК очищены, копия сохранена")

    def resend_all_days(self):
        """Принудительная переотправка: даже дни, помеченные отправленными."""
        if not self._employee_sync_ready():
            ui.toast(self, "Нет регистрации сотрудника — отправка невозможна", "warn"); return
        if self._outbox_busy:
            ui.toast(self, "Отправка уже идёт, подождите…"); return
        if not messagebox.askyesno(
                "Переотправить все дни",
                "Отправить на сервер все локальные дни заново?\n\n"
                "Одобренные руководителем дни не затрагиваются. "
                "Неодобренные дни будут перезаписаны локальной версией."):
            return
        added = self.db.force_backfill_outbox(self.db.get("employee_id", ""))
        self._log_sync("outbox", "принудительная переотправка: дней %d" % added)
        if self.kick_outbox():
            ui.toast(self, "Переотправка запущена: %d дней" % added)
        else:
            ui.toast(self, "Нечего отправлять")

    def _build_header(self):
        head = tk.Frame(self, bg=T["accent"], height=ui.px(74))
        head.pack(fill="x")
        head.pack_propagate(False)
        left = tk.Frame(head, bg=T["accent"])
        left.pack(side="left", padx=22)
        tk.Label(left, text="ТАБЕЛЬ 2.0", bg=T["accent"], fg="white", font=(FONT, ui.px(18), "bold")).pack(anchor="w", pady=(ui.px(14), 0))
        role_text = "Руководитель" if self.role == "manager" else "Сотрудник"
        tk.Label(left, text="учёт рабочего времени и выплат   •   режим: %s   •   v%s"
                 % (role_text, APP_VERSION), bg=T["accent"], fg="#DCEBF8", font=F_SMALL).pack(anchor="w")
        right = tk.Frame(head, bg=T["accent"])
        right.pack(side="right", padx=22)
        self.lbl_today = tk.Label(right, bg=T["accent"], fg="white", font=(FONT, ui.px(11), "bold"))
        self.lbl_today.pack(anchor="e", pady=(16, 0))
        today = dt.date.today()
        self.lbl_today.config(text="Сегодня: %s, %d %s %d" % (WEEKDAYS_RU[today.weekday()], today.day, MONTHS_RU[today.month - 1].lower(), today.year))
        row2 = tk.Frame(right, bg=T["accent"])
        row2.pack(anchor="e")
        self.lbl_week_head = tk.Label(row2, bg=T["accent"], fg="#DCEBF8", font=F_SMALL)
        self.lbl_week_head.pack(side="left")
        lbl_scale = tk.Label(row2, text="   •   Масштаб", bg=T["accent"], fg="#DCEBF8",
                             font=F_SMALL, cursor="hand2")
        lbl_scale.pack(side="left")
        lbl_scale.bind("<Button-1>", lambda e: self.open_scale_dialog())

    def _build_manager_ui(self):
        nb = getattr(self, "nb", None)
        if nb is not None:
            nb.destroy(); self.nb = None
        mr = getattr(self, "manager_root", None)
        if mr is not None: mr.destroy()
        ev = getattr(self, "_employee_view", None)
        if ev is not None:
            ev.destroy(); self._employee_view = None
        self.manager_root = ManagerRoot(self)
        self.manager_root.pack(fill="both", expand=True, padx=14, pady=(10, 12))

    def _build_employee_ui(self):
        mr = getattr(self, "manager_root", None)
        if mr is not None:
            mr.destroy(); self.manager_root = None
        ev = getattr(self, "_employee_view", None)
        if ev is not None:
            ev.destroy(); self._employee_view = None
        nb = getattr(self, "nb", None)
        if nb is not None: nb.destroy()
        self.nb = ttk.Notebook(self)
        self.nb.pack(fill="both", expand=True, padx=14, pady=(10, 12))
        self.tab_day = tk.Frame(self.nb, bg=T["bg"])
        self.tab_week = tk.Frame(self.nb, bg=T["bg"])
        self.tab_hist = tk.Frame(self.nb, bg=T["bg"])
        self.tab_set = tk.Frame(self.nb, bg=T["bg"])
        self.nb.add(self.tab_day, text="Рабочий день")
        self.nb.add(self.tab_week, text="Неделя")
        self.nb.add(self.tab_hist, text="История")
        self.nb.add(self.tab_set, text="Настройки")
        self.nb.bind("<<NotebookTabChanged>>", self._on_tab)
        self._build_day_tab()
        self._build_week_tab()
        self._build_hist_tab()
        self._build_settings_tab()

    def show_employee_view(self, emp, archived=False):
        ev = getattr(self, "_employee_view", None)
        if ev is not None:
            ev.destroy(); self._employee_view = None
        try:
            self._employee_view = EmployeeView(self, emp, archived=archived)
        except Exception:
            self._employee_view = None
            messagebox.showerror("Сбой экрана сотрудника", traceback.format_exc()); return
        if self.manager_root is not None: self.manager_root.pack_forget()
        self._employee_view.pack(fill="both", expand=True, padx=14, pady=(0, 12))

    def close_employee_view(self):
        ev = getattr(self, "_employee_view", None)
        if ev is not None:
            ev.destroy(); self._employee_view = None
        if self.manager_root is not None and not self.manager_root.winfo_ismapped():
            self.manager_root.pack(fill="both", expand=True, padx=14, pady=(10, 12))
            self.manager_root.refresh_list()

    def _build_day_tab(self):
        root = self.tab_day
        root.columnconfigure(0, weight=3, uniform="c")
        root.columnconfigure(1, weight=2, uniform="c")
        root.rowconfigure(1, weight=1)
        bar = tk.Frame(root, bg=T["surface"], highlightbackground=T["border"], highlightthickness=1)
        bar.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(6, 10))
        ttk.Button(bar, text="◀", style="Nav.TButton", command=lambda: self.shift_day(-1)).pack(side="left", padx=(10, 6), pady=8)
        self.lbl_wd = tk.Label(bar, bg=T["surface"], fg=T["accent_dark"], font=(FONT, ui.px(15), "bold"))
        self.lbl_wd.pack(side="left", padx=(4, 10))
        self.lbl_date = tk.Label(bar, bg=T["surface"], fg=T["text"], font=(FONT, ui.px(13)))
        self.lbl_date.pack(side="left")
        ttk.Button(bar, text="▶", style="Nav.TButton", command=lambda: self.shift_day(1)).pack(side="left", padx=8)
        ttk.Button(bar, text="Сегодня", style="Ghost.TButton", command=lambda: self.load_date(dt.date.today())).pack(side="left", padx=4)
        self.lbl_saved = tk.Label(bar, bg=T["surface"], fg=T["ok"], font=F_SMALL)
        self.lbl_saved.pack(side="right", padx=14)

        left = ScrollFrame(root)
        left.grid(row=1, column=0, sticky="nsew", padx=(0, 8))
        left.inner.columnconfigure(0, weight=1)

        c_time = Card(left.inner, "Время работы")
        c_time.grid(row=0, column=0, sticky="new")
        b = c_time.body
        row = tk.Frame(b, bg=T["surface"])
        row.pack(fill="x")
        self.f_start = Field(row, "Начало работы", width=8, hint="8  или  8:00")
        self.f_start.pack(side="left", padx=(0, 14))
        self.f_end = Field(row, "Конец работы", width=8, hint="17:15  или  17.15")
        self.f_end.pack(side="left", padx=(0, 14))
        self.f_start.var.trace_add("write", lambda *a: self.recalc())
        self.f_end.var.trace_add("write", lambda *a: self.recalc())

        lunchbox = tk.Frame(b, bg=T["surface"])
        lunchbox.pack(fill="x", pady=(10, 0))
        self.t_lunch = Toggle(lunchbox, "Был обед (вычесть из времени)", command=self.toggle_lunch)
        self.t_lunch.pack(anchor="w")

        self.lunch_panel = tk.Frame(b, bg=T["surface_alt"], highlightthickness=1, highlightbackground=T["border"])
        inner = tk.Frame(self.lunch_panel, bg=T["surface_alt"])
        inner.pack(fill="x", padx=12, pady=10)
        self.f_lunch = Field(inner, "Обед, минут", width=8, hint="30  •  45  •  1:00")
        self.f_lunch.configure(bg=T["surface_alt"])
        for ch in self.f_lunch.winfo_children():
            try: ch.configure(bg=T["surface_alt"])
            except tk.TclError: pass
        self.f_lunch.pack(side="left")
        self.f_lunch.var.trace_add("write", lambda *a: self.recalc())
        for m in ("30", "45", "60"):
            ttk.Button(inner, text=m + " мин", style="Ghost.TButton",
                       command=lambda v=m: (self.f_lunch.set(v), self.recalc())).pack(side="left", padx=(10, 0), pady=(12, 0))

        c_work = Card(left.inner, "Объём и качество произведённых работ")
        c_work.grid(row=1, column=0, sticky="new", pady=(10, 0))
        self.txt_works = tk.Text(c_work.body, height=5, font=(FONT, ui.px(11)), wrap="word", bg=T["white"], fg=T["text"], relief="flat",
                                 highlightthickness=1, highlightbackground=T["border"], highlightcolor=T["accent"], padx=8, pady=6)
        self.txt_works.pack(fill="both", expand=True)

        c_extra = Card(left.inner, "Дополнительные работы")
        c_extra.grid(row=2, column=0, sticky="new", pady=(10, 0))
        be = c_extra.body
        self.t_extra = Toggle(be, "Были дополнительные работы", command=self.toggle_extra)
        self.t_extra.pack(anchor="w")
        self.extra_panel = tk.Frame(be, bg=T["surface_alt"], highlightthickness=1, highlightbackground=T["border"])
        ei = tk.Frame(self.extra_panel, bg=T["surface_alt"])
        ei.pack(fill="x", padx=12, pady=10)
        r1 = tk.Frame(ei, bg=T["surface_alt"])
        r1.pack(fill="x")
        self.f_xstart = self._alt_field(r1, "Начало доп. работ", 8, "10:00")
        self.f_xend = self._alt_field(r1, "Конец доп. работ", 8, "16:30")
        self.f_xrate = self._alt_field(r1, "Ставка доп., ₽/час", 9, "своя ставка")
        for f in (self.f_xstart, self.f_xend, self.f_xrate): f.var.trace_add("write", lambda *a: self.recalc())
        r2 = tk.Frame(ei, bg=T["surface_alt"])
        r2.pack(fill="x", pady=(8, 0))
        self.t_xfixed = Toggle(r2, "Оплата фиксированной суммой (не по часам)", command=self.recalc, bg=T["surface_alt"])
        self.t_xfixed.pack(anchor="w")
        self.f_xfixed = self._alt_field(r2, "Сумма за доп. работы, ₽", 12, "например 250")
        self.f_xfixed.var.trace_add("write", lambda *a: self.recalc())
        tk.Label(ei, text="Описание дополнительных работ", bg=T["surface_alt"], fg=T["text_muted"], font=F_SMALL).pack(anchor="w", pady=(10, 2))
        self.txt_xworks = tk.Text(ei, height=2, font=(FONT, ui.px(10)), wrap="word", bg=T["white"], fg=T["text"], relief="flat",
                                  highlightthickness=1, highlightbackground=T["border"], highlightcolor=T["accent"], padx=8, pady=4)
        self.txt_xworks.pack(fill="x")

        c_pen = Card(left.inner, "Штраф")
        c_pen.grid(row=3, column=0, sticky="new", pady=(10, 0))
        bp = c_pen.body
        self.t_penalty = Toggle(bp, "Был штраф", command=self.toggle_penalty)
        self.t_penalty.pack(anchor="w")
        self.penalty_panel = tk.Frame(bp, bg=T["surface_alt"], highlightthickness=1, highlightbackground=T["border"])
        pi = tk.Frame(self.penalty_panel, bg=T["surface_alt"])
        pi.pack(fill="x", padx=12, pady=10)
        self.f_penalty = self._alt_field(pi, "Сумма штрафа, ₽", 12, "например 500")

        right = ScrollFrame(root)
        right.grid(row=1, column=1, sticky="nsew")
        right.inner.columnconfigure(0, weight=1)

        c_calc = Card(right.inner, "Расчёт за день")
        c_calc.grid(row=0, column=0, sticky="new")
        bc = c_calc.body
        g = tk.Frame(bc, bg=T["surface"])
        g.pack(fill="x")
        g.columnconfigure((0, 1), weight=1, uniform="t")
        self.tile_hours = StatTile(g, "Отработано (основное)", "0 ч 00 мин")
        self.tile_hours.grid(row=0, column=0, sticky="ew", padx=(0, 5), pady=4)
        self.tile_xhours = StatTile(g, "Дополнительно", "0 ч 00 мин")
        self.tile_xhours.grid(row=0, column=1, sticky="ew", padx=(5, 0), pady=4)
        tk.Frame(bc, bg=T["accent_light"], height=1).pack(fill="x", pady=10)

        self.rows_money = {}
        for key, label in (("day", "Оплата за день"), ("extra", "Доп. работы"), ("bonus", "Премия"), ("pen", "Штраф")):
            r = tk.Frame(bc, bg=T["surface"])
            r.pack(fill="x", pady=3)
            tk.Label(r, text=label, bg=T["surface"], fg=T["text"], font=F_BODY).pack(side="left")
            v = tk.Label(r, text="0 ₽", bg=T["surface"], fg=T["text"], font=(FONT, ui.px(12), "bold"))
            v.pack(side="right")
            self.rows_money[key] = v

        tk.Label(bc, text="Премия за день, ₽", bg=T["surface"], fg=T["text_muted"], font=F_SMALL).pack(anchor="w", pady=(6, 0))
        self.f_bonus = Field(bc, "", width=12, justify="right")
        self.f_bonus.pack(fill="x")
        self.f_bonus.var.trace_add("write", lambda *a: self.recalc())

        tk.Frame(bc, bg=T["accent_light"], height=2).pack(fill="x", pady=10)
        tot = tk.Frame(bc, bg=T["surface"])
        tot.pack(fill="x")
        tk.Label(tot, text="ИТОГО ЗА ДЕНЬ", bg=T["surface"], fg=T["accent_dark"], font=F_BODY_B).pack(side="left")
        self.lbl_total_day = tk.Label(tot, text="0 ₽", bg=T["surface"], fg=T["ok"], font=(FONT, ui.px(20), "bold"))
        self.lbl_total_day.pack(side="right")

        c_act = Card(right.inner)
        c_act.grid(row=1, column=0, sticky="new", pady=(10, 0))
        pad = tk.Frame(c_act, bg=T["surface"])
        pad.pack(fill="x", padx=14, pady=12)
        self.btn_save = ttk.Button(pad, text="СОХРАНИТЬ ДЕНЬ   (Ctrl+S)", style="Accent.TButton", command=self.save_day)
        self.btn_save.pack(fill="x")
        row2 = tk.Frame(pad, bg=T["surface"])
        row2.pack(fill="x", pady=(8, 0))
        ttk.Button(row2, text="Заполнить по умолчанию", style="Ghost.TButton", command=self.fill_defaults).pack(side="left", expand=True, fill="x", padx=(0, 4))
        self.btn_clear = ttk.Button(row2, text="Очистить день", style="Danger.TButton", command=self.clear_day)
        self.btn_clear.pack(side="left", expand=True, fill="x", padx=(4, 0))
        row3 = tk.Frame(pad, bg=T["surface"])
        row3.pack(fill="x", pady=(8, 0))
        self.lbl_approve = tk.Label(row3, text="", bg=T["surface"], fg=T["text_muted"], font=F_SMALL, anchor="w", justify="left")
        self.lbl_approve.pack(fill="x")

        c_wk = Card(right.inner, "Текущая неделя")
        c_wk.grid(row=2, column=0, sticky="new", pady=(10, 0))
        self.lbl_wk_range = tk.Label(c_wk.body, bg=T["surface"], fg=T["text_muted"], font=F_SMALL)
        self.lbl_wk_range.pack(anchor="w")
        self.wk_mini = tk.Frame(c_wk.body, bg=T["surface"])
        self.wk_mini.pack(fill="both", expand=True, pady=(6, 0))

    def _alt_field(self, parent, label, width, hint):
        f = Field(parent, label, width=width, hint=hint)
        f.configure(bg=T["surface_alt"])
        for ch in f.winfo_children():
            try: ch.configure(bg=T["surface_alt"])
            except tk.TclError: pass
        f.pack(side="left", padx=(0, 14))
        return f

    def _build_week_tab(self):
        root = self.tab_week
        root.rowconfigure(1, weight=1)
        root.columnconfigure(0, weight=1)
        bar = tk.Frame(root, bg=T["surface"], highlightbackground=T["border"], highlightthickness=1)
        bar.grid(row=0, column=0, sticky="ew", pady=(6, 10))
        ttk.Button(bar, text="◀", style="Nav.TButton", command=lambda: self.shift_week(-1)).pack(side="left", padx=(10, 6), pady=8)
        self.lbl_week = tk.Label(bar, bg=T["surface"], fg=T["accent_dark"], font=(FONT, ui.px(14), "bold"))
        self.lbl_week.pack(side="left", padx=8)
        ttk.Button(bar, text="▶", style="Nav.TButton", command=lambda: self.shift_week(1)).pack(side="left", padx=6)
        ttk.Button(bar, text="Текущая неделя", style="Ghost.TButton", command=lambda: self.load_date(dt.date.today())).pack(side="left")
        ttk.Button(bar, text="Excel: неделя", style="Ghost.TButton", command=lambda: self.export("week", "xlsx")).pack(side="right", padx=(4, 10))
        ttk.Button(bar, text="PDF: неделя", style="Ghost.TButton", command=lambda: self.export("week", "pdf")).pack(side="right", padx=4)
        ttk.Button(bar, text="Карточка за месяц (PDF)", style="Accent.TButton", command=lambda: self.export("month", "pdf")).pack(side="right", padx=4)
        ttk.Button(bar, text="Распечатать график", style="Ghost.TButton", command=self.print_chart).pack(side="right", padx=4)
        ttk.Button(bar, text="Показать график", style="Ghost.TButton", command=self.show_chart).pack(side="right", padx=4)
        self.week_table = WeekTable(root, on_open_day=self._table_open_day)
        self.week_table.grid(row=1, column=0, sticky="nsew")
        foot = tk.Frame(root, bg=T["bg"])
        foot.grid(row=2, column=0, sticky="ew", pady=(10, 0))
        foot.columnconfigure((0, 1, 2, 3, 4), weight=1, uniform="f")
        self.w_tiles = {}
        for i, (k, lab, col) in enumerate([("days", "Отработано дней", None), ("hours", "Основных часов", None),
                                           ("xhours", "Доп. часов", None), ("bonus", "Премии", None),
                                           ("total", "ИТОГО К ВЫПЛАТЕ", T["ok"])]):
            t = StatTile(foot, lab, "—", color=col, bg=T["surface"])
            t.grid(row=0, column=i, sticky="ew", padx=4)
            self.w_tiles[k] = t
        paybar = tk.Frame(root, bg=T["surface"], highlightbackground=T["border"], highlightthickness=1)
        paybar.grid(row=3, column=0, sticky="ew", pady=(8, 0))
        inner = tk.Frame(paybar, bg=T["surface"])
        inner.pack(fill="x", padx=12, pady=10)
        self.lbl_week_pay = tk.Label(inner, text="", bg=T["surface"], fg=T["text"], font=F_BODY_B, anchor="w")
        self.lbl_week_pay.pack(side="left", fill="x", expand=True)
        tk.Label(inner, text="Дата получения ЗП:", bg=T["surface"], fg=T["text"], font=F_BODY_B).pack(side="left", padx=(16, 8))
        self.f_pay_date = Field(inner, "", width=12, hint="ДД.ММ.ГГГГ")
        self.f_pay_date.pack(side="left")
        self.btn_received = ttk.Button(inner, text="Получил", style="Accent.TButton", command=self.mark_received)
        self.btn_received.pack(side="left", padx=(10, 0))

    def _build_hist_tab(self):
        root = self.tab_hist
        root.rowconfigure(0, weight=1)
        root.columnconfigure(1, weight=1)
        side = Card(root, "Месяцы")
        side.grid(row=0, column=0, sticky="nsw", pady=6, padx=(0, 10))
        self.lst_months = tk.Listbox(side.body, width=22, font=F_BODY, bd=0, bg=T["white"], fg=T["text"], relief="flat",
                                     highlightthickness=1, highlightbackground=T["border"], selectbackground=T["accent"],
                                     selectforeground="white", activestyle="none")
        self.lst_months.pack(fill="both", expand=True, ipady=4)
        self.lst_months.bind("<<ListboxSelect>>", self._hist_pick)
        ttk.Button(side.body, text="Excel: месяц", style="Ghost.TButton", command=lambda: self.export("month", "xlsx")).pack(fill="x", pady=(8, 0))
        ttk.Button(side.body, text="PDF: месяц", style="Ghost.TButton", command=lambda: self.export("month", "pdf")).pack(fill="x", pady=4)
        main = Card(root, "Записи месяца")
        main.grid(row=0, column=1, sticky="nsew", pady=6)
        cols = ("date", "wd", "time", "hours", "xhours", "works", "total")
        titles = ("Дата", "День", "Время", "Часы", "Доп.", "Работы", "Итого, ₽")
        self.htree = ttk.Treeview(main.body, columns=cols, show="headings")
        for c, t, w in zip(cols, titles, HIST_WIDTHS):
            self.htree.heading(c, text=t)
            self.htree.column(c, width=w, anchor="center" if c != "works" else "w", stretch=(c == "works"))
        vs = tk.Scrollbar(main.body, orient="vertical", command=self.htree.yview)
        self.htree.configure(yscrollcommand=vs.set)
        self.htree.pack(side="left", fill="both", expand=True)
        vs.pack(side="right", fill="y")
        self.htree.tag_configure("odd", background="#F7FAFD")
        self.htree.tag_configure("wtotal", background="#E3EDF7", font=F_BODY_B)
        self.htree.tag_configure("mtotal", background="#C9DFF2", font=(FONT, ui.px(11), "bold"))
        self.htree.bind("<Double-1>", self._htree_open_day)

    def _build_settings_tab(self):
        scroll = ScrollFrame(self.tab_set)
        scroll.pack(fill="both", expand=True)
        root = scroll.inner
        root.columnconfigure(0, weight=1)
        root.columnconfigure(1, weight=1)
        c1 = Card(root, "Оплата")
        c1.grid(row=0, column=0, sticky="new", pady=6, padx=(0, 8))
        b = c1.body
        self.s_rate = Field(b, "Ставка за час основной работы, ₽", width=14, justify="left")
        self.s_rate.pack(fill="x", pady=4)
        self.s_xrate = Field(b, "Ставка за час доп. работ, ₽", width=14, justify="left")
        self.s_xrate.pack(fill="x", pady=4)
        c2 = Card(root, "Значения по умолчанию для нового дня")
        c2.grid(row=0, column=1, sticky="new", pady=6)
        b2 = c2.body
        self.s_start = Field(b2, "Начало работы", width=10, justify="left")
        self.s_start.pack(fill="x", pady=4)
        self.s_end = Field(b2, "Конец работы", width=10, justify="left")
        self.s_end.pack(fill="x", pady=4)
        self.s_lunch = Field(b2, "Обед по умолчанию, минут", width=10, justify="left")
        self.s_lunch.pack(fill="x", pady=4)
        c3 = Card(root, "Данные для отчётов")
        c3.grid(row=1, column=0, sticky="new", pady=6, padx=(0, 8))
        self.s_emp = Field(c3.body, "Ф. И. О. работника", width=30, justify="left")
        self.s_emp.pack(fill="x", pady=4)
        self.s_org = Field(c3.body, "Организация / участок", width=30, justify="left")
        self.s_org.pack(fill="x", pady=4)
        ttk.Button(c3.body, text="СОХРАНИТЬ НАСТРОЙКИ", style="Accent.TButton", command=self.save_settings).pack(fill="x", pady=(12, 0))
        c4 = Card(root, "Данные и резервные копии")
        c4.grid(row=1, column=1, sticky="new", pady=6)
        tk.Label(c4.body, text="База данных:", bg=T["surface"], fg=T["text_muted"], font=F_SMALL).pack(anchor="w")
        tk.Label(c4.body, text=self.db.path, bg=T["surface"], fg=T["text"], font=("Consolas", ui.px(8)), wraplength=430, justify="left").pack(anchor="w", pady=(0, 10))
        ttk.Button(c4.body, text="Сохранить резервную копию (.json)", style="Ghost.TButton", command=self.backup).pack(fill="x", pady=3)
        ttk.Button(c4.body, text="Восстановить из копии (.json)", style="Ghost.TButton", command=self.restore).pack(fill="x", pady=3)
        ttk.Button(c4.body, text="Открыть папку с данными", style="Ghost.TButton", command=self.open_folder).pack(fill="x", pady=3)
        c5 = Card(root, "Синхронизация и аккаунт")
        c5.grid(row=2, column=0, columnspan=2, sticky="new", pady=6)
        b5 = c5.body
        self.lbl_reg = tk.Label(b5, text="", bg=T["surface"], fg=T["text"], font=F_BODY_B, anchor="w")
        self.lbl_reg.pack(fill="x")
        self.lbl_dev = tk.Label(b5, text="", bg=T["surface"], fg=T["text_muted"], font=("Consolas", ui.px(8)), anchor="w", wraplength=760, justify="left")
        self.lbl_dev.pack(fill="x", pady=(2, 4))
        self.lbl_sync_stat = tk.Label(b5, text="", bg=T["surface"], fg=T["text_muted"], font=F_SMALL, anchor="w", wraplength=760, justify="left")
        self.lbl_sync_stat.pack(fill="x", pady=(0, 8))
        rowb = tk.Frame(b5, bg=T["surface"])
        rowb.pack(fill="x")
        ttk.Button(rowb, text="Регистрация (новый аккаунт)", style="Accent.TButton", command=self.open_registration).pack(side="left")
        ttk.Button(rowb, text="Показать токен", style="Ghost.TButton", command=self.show_token).pack(side="left", padx=(8, 0))
        ttk.Button(rowb, text="Восстановить аккаунт", style="Ghost.TButton", command=self.open_restore).pack(side="left", padx=(8, 0))
        ttk.Button(rowb, text="Опросить сейчас", style="Ghost.TButton", command=self._poll_now).pack(side="left", padx=(8, 0))
        ttk.Button(rowb, text="Отправить всё на сервер", style="Ghost.TButton", command=self.send_all_days).pack(side="left", padx=(8, 0))
        ttk.Button(rowb, text="Переотправить все дни", style="Ghost.TButton", command=self.resend_all_days).pack(side="left", padx=(8, 0))
        ttk.Button(rowb, text="Очистить записи на ПК", style="Danger.TButton", command=self.clear_local_days).pack(side="left", padx=(8, 0))
        self.lbl_outbox = tk.Label(b5, text="", bg=T["surface"], fg=T["text_muted"], font=F_SMALL, anchor="w")
        self.lbl_outbox.pack(fill="x", pady=(6, 0))
        self.load_settings()

    def toggle_lunch(self):
        if self.t_lunch.get():
            self.lunch_panel.pack(fill="x", pady=(6, 0))
            if not self.f_lunch.get().strip(): self.f_lunch.set(self.db.get("default_lunch", "60"))
        else: self.lunch_panel.pack_forget()
        self.recalc()

    def toggle_extra(self):
        if self.t_extra.get():
            self.extra_panel.pack(fill="x", pady=(6, 0))
            if not self.f_xrate.get().strip(): self.f_xrate.set(self.db.get("extra_rate", "250"))
        else: self.extra_panel.pack_forget()
        self.recalc()

    def toggle_penalty(self):
        if self.t_penalty.get(): self.penalty_panel.pack(fill="x", pady=(6, 0))
        else: self.penalty_panel.pack_forget()
        self.recalc()

    def collect(self):
        e = DayEntry(date=self.current.isoformat())
        e.start = parse_time(self.f_start.get())
        e.end = parse_time(self.f_end.get())
        e.lunch_on = self.t_lunch.get()
        e.lunch_min = parse_duration(self.f_lunch.get()) if e.lunch_on else 0
        e.works = self.txt_works.get("1.0", "end").strip()
        e.extra_on = self.t_extra.get()
        e.extra_start = parse_time(self.f_xstart.get())
        e.extra_end = parse_time(self.f_xend.get())
        e.extra_works = self.txt_xworks.get("1.0", "end").strip()
        e.extra_use_fixed = self.t_xfixed.get()
        e.extra_rate = _f(self.f_xrate.get(), self.db.get_float("extra_rate", 250))
        e.extra_fixed = _f(self.f_xfixed.get(), 0)
        e.bonus = _f(self.f_bonus.get(), 0)
        e.penalty_on = self.t_penalty.get()
        e.penalty = _f(self.f_penalty.get(), 0) if e.penalty_on else 0
        e.rate = self.db.get_float("rate", 250)
        return e

    def recalc(self, *_):
        if self._loading: return
        e = self.collect()
        self.tile_hours.set(fmt_hm(e.work_min))
        self.tile_xhours.set(fmt_hm(e.extra_min))
        self.rows_money["day"].config(text=fmt_money(e.day_pay))
        self.rows_money["extra"].config(text=fmt_money(e.extra_pay))
        self.rows_money["bonus"].config(text=fmt_money(e.bonus))
        self.rows_money["pen"].config(text=("−" + fmt_money(e.penalty)) if e.penalty else fmt_money(0))
        self.lbl_total_day.config(text=fmt_money(e.total_pay))

    def load_date(self, d):
        self.current = d
        if self.role == "manager" or getattr(self, "nb", None) is None:
            return
        self._loading = True
        e = self.db.load_day(d)
        self.lbl_wd.config(text=WEEKDAYS_RU[d.weekday()])
        self.lbl_date.config(text="%02d.%02d.%d" % (d.day, d.month, d.year))
        self.lbl_week_head.config(text="Неделя: " + week_title(d))
        self.lbl_saved.config(text="● запись сохранена" if not e.is_empty else "")
        self.f_start.set(fmt_time(e.start) if e.start is not None else "")
        self.f_end.set(fmt_time(e.end) if e.end is not None else "")
        self.t_lunch.set(e.lunch_on)
        self.f_lunch.set(e.lunch_min or "")
        self.txt_works.delete("1.0", "end")
        self.txt_works.insert("1.0", e.works)
        self.t_extra.set(e.extra_on)
        self.f_xstart.set(fmt_time(e.extra_start) if e.extra_start is not None else "")
        self.f_xend.set(fmt_time(e.extra_end) if e.extra_end is not None else "")
        self.f_xrate.set(_num(e.extra_rate))
        self.t_xfixed.set(e.extra_use_fixed)
        self.f_xfixed.set(_num(e.extra_fixed) if e.extra_fixed else "")
        self.txt_xworks.delete("1.0", "end")
        self.txt_xworks.insert("1.0", e.extra_works)
        self.f_bonus.set(_num(e.bonus) if e.bonus else "")
        self.t_penalty.set(e.penalty_on)
        self.f_penalty.set(_num(e.penalty) if e.penalty else "")
        self.lunch_panel.pack_forget()
        self.extra_panel.pack_forget()
        self.penalty_panel.pack_forget()
        if e.lunch_on: self.lunch_panel.pack(fill="x", pady=(6, 0))
        if e.extra_on: self.extra_panel.pack(fill="x", pady=(6, 0))
        if e.penalty_on: self.penalty_panel.pack(fill="x", pady=(6, 0))
        self._loading = False
        self.recalc()
        self._set_locked(bool(e.approved_at) or self.db.week_received(d), e)
        self.refresh_week()

    def _set_locked(self, locked, e=None):
        self._locked = locked
        st = "disabled" if locked else "normal"
        for w in (self.f_start.entry, self.f_end.entry, self.f_lunch.entry, self.f_xstart.entry,
                  self.f_xend.entry, self.f_xrate.entry, self.f_xfixed.entry, self.f_bonus.entry,
                  self.f_penalty.entry, self.txt_works, self.txt_xworks):
            w.config(state=st)
        for t in (self.t_lunch, self.t_extra, self.t_xfixed, self.t_penalty): t.cb.config(state=st)
        self.btn_save.config(state=st)
        self.btn_clear.config(state=st)
        if e is None: e = self.db.load_day(self.current)
        if locked and self.db.week_received(self.current):
            rec = _fmt_date_ru(self.db.received_on(self.current))
            self.lbl_approve.config(text="Неделя закрыта окончательно (получена %s) — запись неизменяема" % (rec or "—"), fg=T["text_muted"])
        elif e.approved_at:
            self.lbl_approve.config(text="✓ Одобрено руководителем " + e.approved_at[:16].replace("T", " "), fg=APPROVED_COLOR)
        elif e.is_empty:
            self.lbl_approve.config(text="Одобрение руководителем — после заполнения дня", fg=T["text_muted"])
        else:
            self.lbl_approve.config(text="День не одобрен руководителем", fg=T["warn"])

    def shift_day(self, n): self.load_date(self.current + dt.timedelta(days=n))
    def shift_week(self, n): self.load_date(self.current + dt.timedelta(weeks=n))
    def fill_defaults(self):
        self.f_start.set(self.db.get("default_start", "8:00"))
        self.f_end.set(self.db.get("default_end", "17:00"))
        self.recalc()

    def save_day(self):
        if getattr(self, "_locked", False):
            ui.toast(self, "Запись одобрена или неделя закрыта — изменения запрещены", "warn"); return
        e = self.collect()
        if e.start is not None and e.end is None:
            messagebox.showwarning("Не хватает данных", "Укажите время окончания работы."); return
        if e.extra_on and (e.extra_start is None or e.extra_end is None) and not e.extra_use_fixed:
            messagebox.showwarning("Дополнительные работы", "Укажите начало и конец доп. работ или включите оплату фиксированной суммой."); return
        e.version = self.db.increment_day_version(self.current)
        can_send = self._employee_sync_ready()
        e.sync_status = "pending" if can_send else "local"
        self.db.save_day(e)
        if can_send:
            self.db.queue_day(e, self.db.get("employee_id", ""))
            self._log_sync("save", "день %s сохранён, версия %s, в очереди %d"
                           % (e.date, e.version, self.db.outbox_size()))
            self.kick_outbox()
        self.lbl_saved.config(text="● сохранено " + dt.datetime.now().strftime("%H:%M:%S"))
        ui.toast(self, "День %02d.%02d сохранён — %s%s" % (
            self.current.day, self.current.month, fmt_money(e.total_pay),
            " и отправляется на сервер" if can_send else " (локально)"))
        self.refresh_week()
        self.refresh_history()

    def clear_day(self):
        if getattr(self, "_locked", False):
            ui.toast(self, "Запись одобрена или неделя закрыта — удаление запрещено", "warn"); return
        if messagebox.askyesno("Очистить день", "Удалить запись за %02d.%02d.%d?" % (self.current.day, self.current.month, self.current.year)):
            self.db.delete_day(self.current)
            self.load_date(self.current)
            ui.toast(self, "Запись удалена", "warn")

    def mark_received(self):
        pay_date = _parse_date_ru(self.f_pay_date.get())
        if pay_date is None:
            ui.toast(self, "Введите дату получения в формате ДД.ММ.ГГГГ", "warn"); return
        monday = week_start(self.current)
        self.db.set_received(monday, pay_date.isoformat())
        version = self.db.increment_week_version(monday)
        emp_id, emp_tok = self._employee_creds()
        if SYNC_AVAILABLE and self.sync_client and emp_id and emp_tok:
            self.sync_client.send_async("payment_received", emp_id, emp_tok, monday.isoformat(), pay_date.isoformat(), version)
        ui.toast(self, "Отметка «Получил» сохранена и отправлена на сервер")
        self.refresh_week()

    def _table_open_day(self, date_iso):
        self.load_date(dt.date.fromisoformat(date_iso))
        self.nb.select(self.tab_day)

    def _htree_open_day(self, _e):
        sel = self.htree.selection()
        if sel and sel[0].startswith("d:"):
            self.load_date(dt.date.fromisoformat(sel[0][2:]))
            self.nb.select(self.tab_day)

    def refresh_week(self):
        days = self.db.week_days(self.current)
        self.lbl_week.config(text=week_title(self.current))
        self.lbl_wk_range.config(text="Понедельник — воскресенье: " + week_title(self.current))
        self.week_table.clear()
        today = dt.date.today()
        for i, e in enumerate(days):
            d = e.date_obj
            bg, fg = "#FFFFFF", T["text"]
            if d == today: bg = T["accent_light"]
            elif d.weekday() >= 5:
                bg = "#EDF3F9"
                fg = T["text_muted"] if e.is_empty else T["text"]
            elif i % 2: bg = "#F7FAFD"
            approved = True if e.approved_at else (False if not e.is_empty else None)
            self.week_table.add_row(e.date, _week_values(e), bg=bg, fg=fg, approved=approved)
        t = Totals(days)
        closed = self.db.week_received(self.current)
        total_vals = ("", "ИТОГО", "", fmt_hm_short(t.work_min), "", fmt_hm_short(t.extra_min),
                      "Отработано дней: %d   •   всего %s" % (t.worked_days, fmt_hm(t.total_min)),
                      fmt_money(t.day_pay), fmt_money(t.extra_pay), fmt_money(t.bonus),
                      fmt_money(t.penalty), fmt_money(t.total_pay), "")
        self.week_table.add_row(None, total_vals, bg="#D6E6F4", fg=APPROVED_COLOR if closed else T["text"], is_total=True)
        self.w_tiles["days"].set(str(t.worked_days))
        self.w_tiles["hours"].set(fmt_hm(t.work_min))
        self.w_tiles["xhours"].set(fmt_hm(t.extra_min))
        self.w_tiles["bonus"].set(fmt_money(t.bonus))
        self.w_tiles["total"].set(fmt_money(t.total_pay))
        filled = [e for e in days if not e.is_empty]
        appr = sum(1 for e in filled if e.approved_at)
        rec = _fmt_date_ru(self.db.received_on(self.current))
        sig = "✓" if closed else "—"
        self.lbl_week_pay.config(text="Одобрено дней: %d из %d   •   Дата получения ЗП: %s   •   Подпись: %s%s"
                                 % (appr, len(filled), rec or "—", sig, "   •   неделя неизменяема" if closed else ""),
                                 fg=APPROVED_COLOR if closed else T["text"])
        if closed:
            self.f_pay_date.set(rec)
            self.f_pay_date.entry.config(state="disabled")
            self.btn_received.config(state="disabled")
        else:
            self.f_pay_date.entry.config(state="normal")
            self.btn_received.config(state="normal")
        for w in self.wk_mini.winfo_children(): w.destroy()
        for e in days:
            d = e.date_obj
            r = tk.Frame(self.wk_mini, bg=T["surface"])
            r.pack(fill="x", pady=1)
            nm = "%s %02d.%02d" % (["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"][d.weekday()], d.day, d.month)
            fg = T["accent_dark"] if d == self.current else (T["text_muted"] if e.is_empty else T["text"])
            tk.Label(r, text=nm, bg=T["surface"], fg=fg, font=F_BODY_B if d == self.current else F_BODY).pack(side="left")
            tk.Label(r, text=(fmt_money(e.total_pay) if not e.is_empty else "—"), bg=T["surface"], fg=fg, font=F_BODY).pack(side="right")
            tk.Label(r, text=(fmt_hm_short(e.total_min) if not e.is_empty else ""), bg=T["surface"], fg=T["text_muted"], font=F_SMALL).pack(side="right", padx=10)
        sep = tk.Frame(self.wk_mini, bg=T["accent_light"], height=2)
        sep.pack(fill="x", pady=6)
        r = tk.Frame(self.wk_mini, bg=T["surface"])
        r.pack(fill="x")
        tk.Label(r, text="За неделю", bg=T["surface"], fg=T["accent_dark"], font=F_BODY_B).pack(side="left")
        tk.Label(r, text=fmt_money(t.total_pay), bg=T["surface"], fg=T["ok"], font=(FONT, ui.px(13), "bold")).pack(side="right")

    def refresh_history(self):
        months = self.db.filled_months()
        cur = self.current.strftime("%Y-%m")
        if cur not in months: months = [cur] + months
        self.lst_months.delete(0, "end")
        self._months = months
        for m in months:
            y, mm = m.split("-")
            self.lst_months.insert("end", "  %s %s" % (MONTHS_RU[int(mm) - 1], y))
        if cur in months:
            i = months.index(cur)
            self.lst_months.selection_clear(0, "end")
            self.lst_months.selection_set(i)
        self._fill_history(self.current)

    def _hist_pick(self, _e):
        sel = self.lst_months.curselection()
        if not sel: return
        y, m = self._months[sel[0]].split("-")
        self._fill_history(dt.date(int(y), int(m), 1))

    def _fill_history(self, anchor):
        self.htree.delete(*self.htree.get_children())
        days = self.db.month_days(anchor)
        wk_buf, i = [], 0
        for e in days:
            d = e.date_obj
            if not e.is_empty:
                self.htree.insert("", "end", iid="d:" + e.date, tags=("odd",) if i % 2 else (), values=(
                    "%02d.%02d.%d" % (d.day, d.month, d.year),
                    ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"][d.weekday()],
                    "%s — %s" % (fmt_time(e.start), fmt_time(e.end)) if e.start is not None and e.end is not None else "—",
                    fmt_hm_short(e.work_min), fmt_hm_short(e.extra_min) if e.extra_min else "—",
                    e.works.replace("\n", " ")[:150], fmt_money(e.total_pay)))
                i += 1
            wk_buf.append(e)
            if d.weekday() == 6 or d == days[-1].date_obj:
                t = Totals(wk_buf)
                if t.worked_days:
                    self.htree.insert("", "end", tags=("wtotal",), values=(
                        "", "", "", fmt_hm_short(t.work_min), fmt_hm_short(t.extra_min),
                        "Итого за неделю • дней: %d" % t.worked_days, fmt_money(t.total_pay)))
                wk_buf = []
        mt = Totals(days)
        self.htree.insert("", "end", tags=("mtotal",), values=(
            "", "", "", fmt_hm_short(mt.work_min), fmt_hm_short(mt.extra_min),
            "ИТОГО ЗА %s • дней: %d" % (month_title(anchor).upper(), mt.worked_days), fmt_money(mt.total_pay)))
        self.htree.insert("", "end", tags=("mtotal",), values=(
            "", "", "", "", "",
            "из них: оплата %s + доп %s + премия %s − штраф %s" % (fmt_money(mt.day_pay), fmt_money(mt.extra_pay), fmt_money(mt.bonus), fmt_money(mt.penalty)), ""))
        self._hist_anchor = anchor

    def _on_tab(self, _e):
        try: tab = self.nb.index(self.nb.select())
        except Exception: return
        if tab == 1: self.refresh_week()
        elif tab == 2: self.refresh_history()

    def load_settings(self):
        self.s_rate.set(self.db.get("rate", "250"))
        self.s_xrate.set(self.db.get("extra_rate", "250"))
        self.s_start.set(self.db.get("default_start", "8:00"))
        self.s_end.set(self.db.get("default_end", "17:00"))
        self.s_lunch.set(self.db.get("default_lunch", "60"))
        self.s_emp.set(self.db.get("employee", ""))
        self.s_org.set(self.db.get("organization", ""))
        self._update_sync_panel()

    def save_settings(self):
        self.db.set("rate", _f(self.s_rate.get(), 250))
        self.db.set("extra_rate", _f(self.s_xrate.get(), 250))
        self.db.set("default_start", self.s_start.get() or "8:00")
        self.db.set("default_end", self.s_end.get() or "17:00")
        self.db.set("default_lunch", self.s_lunch.get() or "60")
        self.db.set("employee", self.s_emp.get())
        self.db.set("organization", self.s_org.get())
        ui.toast(self, "Настройки сохранены")
        self.recalc()
        self.refresh_week()

    def backup(self):
        p = filedialog.asksaveasfilename(defaultextension=".json", filetypes=[("Резервная копия", "*.json")],
                                         initialfile="tabel_backup_%s.json" % dt.date.today().isoformat())
        if p:
            self.db.export_json(p)
            ui.toast(self, "Копия сохранена")

    def restore(self):
        p = filedialog.askopenfilename(filetypes=[("Резервная копия", "*.json")])
        if p and messagebox.askyesno("Восстановление", "Записи из файла будут добавлены/перезаписаны. Продолжить?"):
            n = self.db.import_json(p)
            self.load_date(self.current)
            self.refresh_history()
            ui.toast(self, "Восстановлено записей: %d" % n)

    def open_folder(self):
        folder = os.path.dirname(self.db.path)
        try: os.startfile(folder)
        except AttributeError: os.system('xdg-open "%s"' % folder)

    # --------------------------------------------------- график и печать
    def _received_map(self, a, b):
        out = {}
        cur = week_start(a)
        while cur <= b:
            if self.db.week_received(cur):
                out[cur.isoformat()] = self.db.received_on(cur)
            cur += dt.timedelta(days=7)
        return out

    def _chart_provider(self, mode):
        if mode == "month":
            a, b = month_range(self.current)
            title = month_title(self.current)
        elif mode == "year":
            a, b = dt.date(self.current.year, 1, 1), dt.date(self.current.year, 12, 31)
            title = "%d год" % self.current.year
        else:
            a, b = week_range(self.current)
            title = "Неделя " + week_title(self.current)
        return title, self.current, self.db.range_days(a, b)

    def _set_chart_mode(self, mode):
        self._chart_mode = mode

    def show_chart(self):
        if not CHARTS_AVAILABLE:
            ui.toast(self, "Модуль графиков не найден: добавьте windows/charts.py", "err"); return
        charts.ChartDialog(self, self.db.get("employee", "") or "Сотрудник",
                           self._chart_provider, mode=self._chart_mode,
                           on_mode=self._set_chart_mode)

    def print_chart(self):
        """Печать графика (не таблицы): PDF графика открывается в просмотрщике."""
        if not CHARTS_AVAILABLE:
            ui.toast(self, "Модуль графиков не найден: добавьте windows/charts.py", "err"); return
        mode = getattr(self, "_chart_mode", "week")
        title, anchor, days = self._chart_provider(mode)
        groups = charts.build_groups(days, mode, anchor)
        meta = {"employee": self.db.get("employee", ""),
                "organization": self.db.get("organization", "")}
        path = os.path.join(tempfile.gettempdir(),
                            "tabel_chart_%s.pdf" % dt.datetime.now().strftime("%y%m%d_%H%M%S"))
        try:
            _ensure_pdf_fonts()
            reports.export_chart_pdf(path, "График заработков: " + title, groups, meta)
        except ImportError as ex:
            messagebox.showerror("Нет библиотеки", str(ex)); return
        except Exception as ex:
            messagebox.showerror("Ошибка подготовки графика", str(ex)); return
        _open_pdf(path, self)

    def export(self, period, fmt):
        if period == "week":
            a, b = week_range(self.current)
            title = "Неделя " + week_title(self.current)
            name = "tabel_nedelya_%s" % a.isoformat()
        else:
            anchor = getattr(self, "_hist_anchor", self.current)
            a, b = month_range(anchor)
            title = ("Карточка учёта рабочего времени и выплат\nза %s"
                     % month_title(anchor))
            name = "tabel_%s" % anchor.strftime("%Y-%m")
        days = self.db.range_days(a, b)
        ext = ".xlsx" if fmt == "xlsx" else ".pdf"
        path = filedialog.asksaveasfilename(defaultextension=ext, initialfile=name + ext, filetypes=[(ext[1:].upper(), "*" + ext)])
        if not path: return
        meta = {"employee": self.db.get("employee", ""), "organization": self.db.get("organization", ""),
                "rate": self.db.get("rate", "250"), "period": period,
                "received": self._received_map(a, b)}
        try:
            if fmt == "xlsx": reports.export_xlsx(path, title, days, meta)
            else:
                _ensure_pdf_fonts()
                reports.export_pdf(path, title, days, meta)
        except ImportError as ex:
            messagebox.showerror("Нет библиотеки", str(ex)); return
        ui.toast(self, "Файл сохранён")
        if messagebox.askyesno("Готово", "Файл сохранён.\nОткрыть его сейчас?"):
            try: os.startfile(path)
            except AttributeError: os.system('xdg-open "%s"' % path)

    def _on_close(self):
        try:
            if not getattr(self, "_locked", False) and self.role != "manager":
                e = self.collect()
                if not e.is_empty: self.db.save_day(e)
        except Exception: pass
        try: self.db.close()
        except Exception: pass
        self.destroy()

    def destroy(self):
        # Снимаем отложенные вызовы до уничтожения окна, иначе Tk пишет
        # «invalid command name ...» в журнал синхронизации.
        for aid in (getattr(self, "_after_poll", None), getattr(self, "_after_queue", None),
                    getattr(self, "_after_outbox", None)):
            if aid:
                try: self.after_cancel(aid)
                except Exception: pass
        self._after_poll = None
        self._after_queue = None
        self._after_outbox = None
        super().destroy()

# ------------------------------------------------------- интерфейс руководителя
class ManagerRoot(tk.Frame):
    def __init__(self, app):
        super().__init__(app, bg=T["bg"])
        self.app = app
        self.list_mode = "active"
        self.top_frame = tk.Frame(self, bg=T["bg"])
        self.top_frame.pack(fill="x", pady=(0, 14))
        self.list_frame = tk.Frame(self, bg=T["bg"])
        self.list_frame.pack(fill="both", expand=True)
        self.footer = tk.Frame(self, bg=T["bg"])
        self.footer.pack(fill="x", side="bottom", pady=(10, 0))
        self.btn_archived = tk.Button(self.footer, text="Архивные сотрудники",
                                      bg="#9AA7B2", fg="#FFFFFF", font=ui.F_BODY_B,
                                      relief="flat", bd=0, cursor="hand2",
                                      command=self.switch_to_archived, padx=20, pady=10)
        self.btn_archived.pack(side="right", padx=20)
        self._build_top_bar()
        self.refresh_list()

    def _build_top_bar(self):
        for w in self.top_frame.winfo_children(): w.destroy()
        if self.list_mode == "active":
            tk.Label(self.top_frame, text="Список сотрудников", bg=T["bg"], fg=T["accent_dark"], font=ui.F_H1).pack(side="left")
            ttk.Button(self.top_frame, text="+ Добавить сотрудника", style="Accent.TButton", command=self.open_add_emp).pack(side="right")
            ttk.Button(self.top_frame, text="Регистрация (новый аккаунт)", style="Ghost.TButton", command=self.app.open_registration).pack(side="right", padx=(0, 12))
            self.btn_archived.config(text="Архивные сотрудники", command=self.switch_to_archived)
        else:
            tk.Label(self.top_frame, text="Архивные сотрудники", bg=T["bg"], fg=T["accent_dark"], font=ui.F_H1).pack(side="left")
            ttk.Button(self.top_frame, text="← К активным сотрудникам", style="Accent.TButton", command=self.switch_to_active).pack(side="right")
            self.btn_archived.config(text="← К активным сотрудникам", command=self.switch_to_active)

    def switch_to_archived(self):
        self.list_mode = "archived"
        self._build_top_bar()
        self.refresh_list()

    def switch_to_active(self):
        self.list_mode = "active"
        self._build_top_bar()
        self.refresh_list()

    def invalidate_cache(self):
        self.app._list_cache["active"]["ts"] = 0
        self.app._list_cache["archived"]["ts"] = 0

    def refresh_list(self, force=False):
        for w in self.list_frame.winfo_children(): w.destroy()
        mgr_id = self.app.db.get("manager_id", "")
        mgr_tok = self.app.db.get("manager_token", "")
        if not (mgr_id and mgr_tok):
            self._show_message("Нет данных руководителя. Выполните регистрацию.")
            return
        cache_key = self.list_mode
        cache = self.app._list_cache[cache_key]
        now = dt.datetime.now().timestamp()
        shown = cache["result"]
        if shown is None:
            disk = self.app._load_list_disk(cache_key)
            if disk is not None:
                shown = disk
                cache["result"] = disk
        if shown is not None:
            if cache_key == "active": self._apply_list_result(shown)
            else: self._apply_archived_result(shown)
            if (now - cache["ts"]) < 60 and not force:
                return
            tk.Label(self.list_frame, text="Обновление списка…",
                     bg=T["bg"], fg=T["text_muted"], font=F_SMALL).pack(pady=(6, 0))
        else:
            tk.Label(self.list_frame, text="Загрузка списка…",
                     bg=T["bg"], fg=T["text_muted"], font=F_BODY).pack(pady=24)
        self.app._mark_flight()
        if self.list_mode == "active":
            self.app.sync_client.send_async("list_employees", mgr_id, mgr_tok, callback=lambda r: self.app.sync_queue.put(("list_emp", r)))
        else:
            self.app.sync_client.send_async("list_archived_employees", mgr_id, mgr_tok, callback=lambda r: self.app.sync_queue.put(("list_arch", r)))

    def apply_list(self, result):
        self.app._clear_flight()
        self.app._list_cache["active"]["result"] = result
        self.app._list_cache["active"]["ts"] = dt.datetime.now().timestamp()
        if result.get("ok"): self.app._save_list_disk("active", result)
        if self.list_mode == "active": self._apply_list_result(result)

    def apply_archived_list(self, result):
        self.app._clear_flight()
        self.app._list_cache["archived"]["result"] = result
        self.app._list_cache["archived"]["ts"] = dt.datetime.now().timestamp()
        if result.get("ok"): self.app._save_list_disk("archived", result)
        if self.list_mode == "archived": self._apply_archived_result(result)

    def _apply_list_result(self, result):
        for w in self.list_frame.winfo_children(): w.destroy()
        if not result.get("ok"):
            self._show_error_retry("Ошибка загрузки списка: %s" % result.get("error")); return
        employees = result.get("employees", []) or []
        if not employees:
            self._show_message("Список сотрудников пуст. Нажмите «+ Добавить сотрудника»."); return
        for emp in employees:
            btn = tk.Button(self.list_frame, text=str(emp.get("name", "")).upper(),
                            bg=T["surface"], fg=T["accent_dark"], font=ui.F_GIANT,
                            relief="flat", bd=0, cursor="hand2", anchor="w", padx=24, pady=18,
                            command=lambda e=emp: self.app.show_employee_view(e, archived=False))
            btn.pack(fill="x", pady=6)
            btn.bind("<Enter>", lambda ev: ev.widget.config(bg=T["accent_light"]))
            btn.bind("<Leave>", lambda ev: ev.widget.config(bg=T["surface"]))

    def _apply_archived_result(self, result):
        for w in self.list_frame.winfo_children(): w.destroy()
        if not result.get("ok"):
            self._show_error_retry("Ошибка загрузки архива: %s" % result.get("error")); return
        employees = result.get("employees", []) or []
        if not employees:
            self._show_message("Архив пуст."); return
        for emp in employees:
            c_date = self._fmt_archive_date(emp.get("created_at", ""))
            a_date = self._fmt_archive_date(emp.get("archived_at", ""))
            text = f"{str(emp.get('name', '')).upper()} ({c_date} — {a_date})"
            btn = tk.Button(self.list_frame, text=text, bg="#9AA7B2", fg="#FFFFFF", font=ui.F_BODY_B,
                            relief="flat", bd=0, cursor="hand2", anchor="w", padx=24, pady=18,
                            command=lambda e=emp: self.app.show_employee_view(e, archived=True))
            btn.pack(fill="x", pady=6)
            btn.bind("<Enter>", lambda ev: ev.widget.config(bg="#8495A6"))
            btn.bind("<Leave>", lambda ev: ev.widget.config(bg="#9AA7B2"))

    def _fmt_archive_date(self, iso_str):
        if not iso_str: return "—"
        try:
            s = str(iso_str)
            y = s[0:4]; m = s[5:7]
            if not y.isdigit() or not m.isdigit(): return "—"
            return f"{m}.{y}"
        except Exception: return "—"

    def _show_message(self, text):
        for w in self.list_frame.winfo_children(): w.destroy()
        tk.Label(self.list_frame, text=text, bg=T["bg"], fg=T["text_muted"], font=F_BODY, wraplength=700, justify="left").pack(pady=24)

    def _show_error_retry(self, text):
        for w in self.list_frame.winfo_children(): w.destroy()
        tk.Label(self.list_frame, text=text, bg=T["bg"], fg=T["text_muted"],
                 font=F_BODY, wraplength=700, justify="left").pack(pady=24)
        ttk.Button(self.list_frame, text="Повторить", style="Accent.TButton",
                   command=lambda: self.refresh_list(force=True)).pack()

    def open_add_emp(self): CreateEmployeeDialog(self.app)

    def on_archive_result(self, result, name):
        self.invalidate_cache()
        if result.get("ok"):
            ui.toast(self.app, f"Сотрудник {name} архивирован")
            self.app.close_employee_view()
            self.refresh_list(force=True)
        else:
            ui.toast(self.app, f"Ошибка архивации: {result.get('error')}", "err")

    def on_unarchive_result(self, result, name):
        self.invalidate_cache()
        if result.get("ok"):
            ui.toast(self.app, f"Сотрудник {name} возвращён из архива")
            self.app.close_employee_view()
            self.switch_to_active()
            self.refresh_list(force=True)
        else:
            ui.toast(self.app, f"Ошибка разархивации: {result.get('error')}", "err")

class EmployeeView(tk.Frame):
    def __init__(self, app, employee, archived=False):
        super().__init__(app, bg=T["bg"])
        self.app = app
        self.emp = employee
        self.archived = archived
        self.current = dt.date.today()
        self.state = {}
        self.payments = {}
        self._meta = {}
        self._chart_mode = "week"
        self._state_retried = False

        top = tk.Frame(self, bg=T["bg"])
        top.pack(fill="x", pady=(0, 10))
        ttk.Button(top, text="← К списку сотрудников", style="Ghost.TButton", command=self.close).pack(side="left")
        tk.Label(top, text=str(employee.get("name", "")).upper(), bg=T["bg"], fg=T["accent_dark"], font=ui.F_GIANT).pack(side="left", padx=18)
        ttk.Button(top, text="Обновить с сервера", style="Ghost.TButton", command=self.request_state).pack(side="right")

        self.nb = ttk.Notebook(self)
        self.nb.pack(fill="both", expand=True)
        self.tab_week = tk.Frame(self.nb, bg=T["bg"])
        self.tab_hist = tk.Frame(self.nb, bg=T["bg"])
        self.tab_set = tk.Frame(self.nb, bg=T["bg"])
        self.nb.add(self.tab_week, text="Неделя")
        self.nb.add(self.tab_hist, text="История")
        self.nb.add(self.tab_set, text="Настройки")
        self.nb.bind("<<NotebookTabChanged>>", self._on_tab)
        self._build_week_tab()
        self._build_hist_tab()
        self._build_set_tab()
        self.request_state()

    def close(self):
        self._cancel_state_timer()
        self.app.close_employee_view()

    def _cancel_state_timer(self):
        aid = getattr(self, "_state_timer", None)
        if aid:
            try: self.after_cancel(aid)
            except Exception: pass
        self._state_timer = None

    def _state_timeout(self):
        self._state_timer = None
        if not self.winfo_exists(): return
        if getattr(self, "_state_status", "") != "loading": return
        self._state_status = "timeout"
        if getattr(self, "lbl_state", None) is not None:
            self.lbl_state.config(
                text="Сервер не ответил за %d с. Нажмите «Обновить с сервера»." % (STATE_TIMEOUT_MS // 1000),
                fg=T["warn"])

    def request_state(self, auto=False):
        mgr_id = self.app.db.get("manager_id", "")
        mgr_tok = self.app.db.get("manager_token", "")
        if not (mgr_id and mgr_tok): return
        if auto:
            if self._state_retried: return
            self._state_retried = True
        self.app._mark_flight()
        self._state_status = "loading"
        if getattr(self, "lbl_state", None) is not None:
            self.lbl_state.config(text="Загрузка данных сотрудника…", fg=T["text_muted"])
        self._cancel_state_timer()
        try:
            self._state_timer = self.after(STATE_TIMEOUT_MS, self._state_timeout)
        except Exception:
            self._state_timer = None
        self.app._log_sync("state", "запрос состояния employee=%s" % str(self.emp.get("employee_id", ""))[:8])
        self.app.sync_client.send_async("fetch_employee_state", mgr_id, mgr_tok, self.emp["employee_id"],
                                        callback=lambda r: self.app.sync_queue.put(("emp_state", r)))

    def _update_state_hint(self):
        """Понятный текст вместо пустоты: пустая неделя, нет данных вообще."""
        if getattr(self, "_state_status", "ok") != "ok": return
        if getattr(self, "lbl_state", None) is None: return
        filled = [e for e in self._week_entries() if not e.is_empty]
        if filled:
            self.lbl_state.config(text="", fg=T["text_muted"])
        elif self.state:
            self.lbl_state.config(
                text="На этой неделе записей нет. У сотрудника есть записи в другие недели.",
                fg=T["text_muted"])
        else:
            self.lbl_state.config(
                text="Записей нет: сотрудник ещё не отправлял дни на сервер.",
                fg=T["text_muted"])

    def apply_state(self, result):
        self._cancel_state_timer()
        self.app._clear_flight()
        if not result.get("ok"):
            err = str(result.get("error", ""))
            self._state_status = "error"
            if getattr(self, "lbl_state", None) is not None:
                self.lbl_state.config(text="Ошибка загрузки: %s. Нажмите «Обновить с сервера»." % err,
                                      fg=T["danger"])
            self.app._log_sync("state", "ошибка: %s" % err)
            if err in ("timeout", "no_connection"):
                self.after(4000, lambda: self.request_state(auto=True))
            else:
                ui.toast(self.app, "Ошибка загрузки данных сотрудника: %s" % err, "err")
            return
        self._state_status = "ok"
        self._state_retried = False
        if getattr(self, "lbl_state", None) is not None:
            self.lbl_state.config(text="", fg=T["text_muted"])
        self._meta = result
        self.state = {}
        for item in result.get("timesheet_state", []) or []:
            date = str(item.get("date") or "").strip()
            payload = item.get("payload") or {}
            entry_data = payload.get("entry") or {}
            if not date or not isinstance(entry_data, dict) or not entry_data: continue
            try: version = int(item.get("version") or 1)
            except (TypeError, ValueError): version = 1
            data = dict(entry_data)
            data.pop("id", None)
            data["date"] = date
            data.setdefault("rate", 250.0)
            data.setdefault("extra_rate", 250.0)
            try: entry = _day_entry_from_dict(data)
            except TypeError: continue
            self.state[date] = {"entry": entry, "version": version, "approved_at": str(payload.get("approved_at") or "")}
        self.payments = {}
        for item in result.get("payment_state", []) or []:
            week_id = str(item.get("week_id") or "").strip()
            if not week_id: continue
            self.payments[week_id] = {"payment_date": str(item.get("payment_date") or ""), "confirmed": bool(item.get("payment_confirmed"))}
        self.refresh_week()
        self.refresh_hist()
        self.refresh_set()
        self.app._log_sync("state", "состояние: дней=%d, выплат=%d" % (len(self.state), len(self.payments)))

    def _build_week_tab(self):
        root = self.tab_week
        root.rowconfigure(2, weight=1)
        root.columnconfigure(0, weight=1)
        bar = tk.Frame(root, bg=T["surface"], highlightbackground=T["border"], highlightthickness=1)
        bar.grid(row=0, column=0, sticky="ew", pady=(6, 10))
        ttk.Button(bar, text="◀", style="Nav.TButton", command=lambda: self.shift_week(-1)).pack(side="left", padx=(10, 6), pady=8)
        self.lbl_week = tk.Label(bar, bg=T["surface"], fg=T["accent_dark"], font=(FONT, ui.px(14), "bold"))
        self.lbl_week.pack(side="left", padx=8)
        ttk.Button(bar, text="▶", style="Nav.TButton", command=lambda: self.shift_week(1)).pack(side="left", padx=6)
        ttk.Button(bar, text="Текущая неделя", style="Ghost.TButton", command=self.goto_today).pack(side="left")
        ttk.Button(bar, text="Распечатать график", style="Ghost.TButton", command=self.print_chart).pack(side="right", padx=4)
        ttk.Button(bar, text="Показать график", style="Ghost.TButton", command=self.show_chart).pack(side="right", padx=4)
        if not self.archived:
            tk.Label(bar, text="Клик по квадрату = одобрить", bg=T["surface"], fg=T["text_muted"], font=F_SMALL).pack(side="right", padx=8)
        else:
            tk.Label(bar, text="Режим архива: только чтение", bg=T["surface"], fg=T["text_muted"], font=F_SMALL).pack(side="right", padx=14)
        self.lbl_state = tk.Label(root, text="Загрузка данных сотрудника…",
                                  bg=T["bg"], fg=T["text_muted"], font=F_SMALL, anchor="w")
        self.lbl_state.grid(row=1, column=0, sticky="ew", pady=(0, 4))
        on_approve = None if self.archived else self._approve_date
        self.week_table = WeekTable(root, on_approve=on_approve)
        self.week_table.grid(row=2, column=0, sticky="nsew")
        if not self.archived:
            paybar = tk.Frame(root, bg=T["surface"], highlightbackground=T["border"], highlightthickness=1)
            paybar.grid(row=3, column=0, sticky="ew", pady=(10, 0))
            self.lbl_week_pay = tk.Label(paybar, text="", bg=T["surface"], fg=T["text"], font=F_BODY_B, anchor="w", padx=12, pady=10)
            self.lbl_week_pay.pack(fill="x")
        else:
            self.lbl_week_pay = None

    def shift_week(self, n):
        self.current += dt.timedelta(weeks=n)
        self.refresh_week()

    def goto_today(self):
        self.current = dt.date.today()
        self.refresh_week()

    def _week_entries(self):
        a, b = week_range(self.current)
        out, cur = [], a
        while cur <= b:
            rec = self.state.get(cur.isoformat())
            out.append(rec["entry"] if rec else DayEntry(date=cur.isoformat()))
            cur += dt.timedelta(days=1)
        return out

    def refresh_week(self):
        self.lbl_week.config(text=week_title(self.current))
        self.week_table.clear()
        days = self._week_entries()
        for i, e in enumerate(days):
            d = e.date_obj
            rec = self.state.get(e.date)
            bg, fg = "#FFFFFF", T["text"]
            if d.weekday() >= 5:
                bg = "#EDF3F9"
                fg = T["text_muted"] if e.is_empty else T["text"]
            elif i % 2: bg = "#F7FAFD"
            approved = True if (rec and rec["approved_at"]) else (False if not e.is_empty else None)
            vals = list(_week_values(e))
            if approved is True: vals[12] = "✓"
            elif approved is False: vals[12] = "■"
            self.week_table.add_row(e.date, vals, bg=bg, fg=fg, approved=approved, clickable_approve=(not self.archived))
        t = Totals(days)
        pay = self.payments.get(week_start(self.current).isoformat())
        closed = bool(pay and pay["confirmed"])
        total_vals = ("", "ИТОГО", "", fmt_hm_short(t.work_min), "", fmt_hm_short(t.extra_min),
                      "Отработано дней: %d   •   всего %s" % (t.worked_days, fmt_hm(t.total_min)),
                      fmt_money(t.day_pay), fmt_money(t.extra_pay), fmt_money(t.bonus),
                      fmt_money(t.penalty), fmt_money(t.total_pay), "")
        self.week_table.add_row(None, total_vals, bg="#D6E6F4", fg=APPROVED_COLOR if closed else T["text"], is_total=True)
        if not self.archived and self.lbl_week_pay is not None:
            filled = [e for e in days if not e.is_empty]
            appr_n = sum(1 for e in filled if (self.state.get(e.date) or {}).get("approved_at"))
            rec_date = _fmt_date_ru(pay["payment_date"]) if pay else ""
            sig = "✓" if closed else "—"
            self.lbl_week_pay.config(text="Одобрено дней: %d из %d   •   Дата получения ЗП: %s   •   Подпись: %s%s"
                                     % (appr_n, len(filled), rec_date or "—", sig, "   •   неделя неизменяема" if closed else ""),
                                     fg=APPROVED_COLOR if closed else T["text"])
        self._update_state_hint()

    def _approve_date(self, date):
        if self.archived: return
        rec = self.state.get(date)
        if not rec or rec["entry"].is_empty: return
        if rec["approved_at"]:
            ui.toast(self.app, "День уже одобрен", "warn"); return
        if rec.get("_approving"):
            return  # запрос уже в пути — второй клик не нужен
        mgr_id = self.app.db.get("manager_id", "")
        mgr_tok = self.app.db.get("manager_token", "")
        if not (mgr_id and mgr_tok):
            ui.toast(self.app, "Нет данных руководителя", "err"); return
        # Оптимистично: галочка появляется сразу, отправка идёт в фоне.
        # Если сервер откажет — вернём прежнее состояние и покажем причину.
        prev = rec.get("approved_at", "")
        rec["_approving"] = True
        rec["approved_at"] = dt.datetime.now().isoformat()
        self.refresh_week()
        ui.toast(self.app, "Одобрено — отправляю на сервер…")
        self.app._log_sync("approve", "запрос date=%s v=%s" % (date, rec["version"]))
        self.app.sync_client.send_async("approve_employee_day", mgr_id, mgr_tok, self.emp["employee_id"], date, rec["version"],
                                        callback=lambda r, d=date, p=prev: self.app.sync_queue.put(("approve_emp", r, d, p)))

    def on_approve_result(self, result, date, prev=""):
        rec = self.state.get(date)
        if rec is not None:
            rec.pop("_approving", None)
        self.app._log_sync("approve", "ответ date=%s status=%s error=%s"
                           % (date, result.get("status") or "-", result.get("error") or "-"))
        if result.get("ok") and result.get("status") == "synced":
            if rec: rec["approved_at"] = dt.datetime.now().isoformat()
            ui.toast(self.app, "День одобрен ✓ — команда ушла на устройство сотрудника")
            self.refresh_week()
        elif result.get("ok") and result.get("status") == "conflict":
            if rec: rec["approved_at"] = prev
            self.refresh_week()
            try: current = int(result.get("current_version") or 0)
            except (TypeError, ValueError): current = 0
            if current <= 0:
                ui.toast(self.app, "Запись ещё не дошла до сервера — попросите сотрудника отправить день.", "warn")
            else:
                ui.toast(self.app, "Сервер отклонил одобрение: запись новее. Обновляю данные с сервера…", "warn")
            self.request_state()
        else:
            if rec: rec["approved_at"] = prev
            self.refresh_week()
            ui.toast(self.app, "Ошибка одобрения: %s" % result.get("error"), "err")

    # --------------------------------------------------- график и печать
    def _received_map(self, a, b):
        return {w: p["payment_date"] for w, p in self.payments.items()
                if p["confirmed"] and a.isoformat() <= w <= b.isoformat()}

    def _state_days_range(self, a, b):
        """Дни диапазона; approved_at подставляется из состояния сервера,
        чтобы в PDF/Excel появились жирные зелёные галочки «Одобрено»."""
        out = []
        for d in sorted(self.state.keys()):
            if a.isoformat() <= d <= b.isoformat():
                rec = self.state[d]
                e = rec["entry"]
                if not e.approved_at and rec.get("approved_at"):
                    e = copy.copy(e)
                    e.approved_at = rec["approved_at"]
                out.append(e)
        return out

    def _chart_provider(self, mode):
        if mode == "month":
            a, b = month_range(self.current)
            title = month_title(self.current)
        elif mode == "year":
            a, b = dt.date(self.current.year, 1, 1), dt.date(self.current.year, 12, 31)
            title = "%d год" % self.current.year
        else:
            a, b = week_range(self.current)
            title = "Неделя " + week_title(self.current)
        return title, self.current, self._state_days_range(a, b)

    def _set_chart_mode(self, mode):
        self._chart_mode = mode

    def show_chart(self):
        if not CHARTS_AVAILABLE:
            ui.toast(self.app, "Модуль графиков не найден: добавьте windows/charts.py", "err"); return
        name = str(self._meta.get("name") or self.emp.get("name") or "")
        charts.ChartDialog(self.app, name or "Сотрудник", self._chart_provider,
                           mode=self._chart_mode, on_mode=self._set_chart_mode)

    def print_chart(self):
        if not CHARTS_AVAILABLE:
            ui.toast(self.app, "Модуль графиков не найден: добавьте windows/charts.py", "err"); return
        mode = getattr(self, "_chart_mode", "week")
        title, anchor, days = self._chart_provider(mode)
        name = str(self._meta.get("name") or self.emp.get("name") or "")
        groups = charts.build_groups(days, mode, anchor)
        meta = {"employee": name, "organization": self.f_org.get().strip()}
        full = "График заработков: %s%s" % (title, (" — " + name) if name else "")
        path = os.path.join(tempfile.gettempdir(),
                            "tabel_chart_%s.pdf" % dt.datetime.now().strftime("%y%m%d_%H%M%S"))
        try:
            _ensure_pdf_fonts()
            reports.export_chart_pdf(path, full, groups, meta)
        except ImportError as ex:
            messagebox.showerror("Нет библиотеки", str(ex)); return
        except Exception as ex:
            messagebox.showerror("Ошибка подготовки графика", str(ex)); return
        _open_pdf(path, self.app)

    def archive_employee(self):
        if self.archived: return
        name = str(self._meta.get("name") or self.emp.get("name") or "")
        if not messagebox.askyesno("Архивировать сотрудника", f"Архивировать сотрудника {name}?\nОн исчезнет из активного списка, но его история останется доступной. Синхронизация с его устройств будет заблокирована."):
            return
        mgr_id = self.app.db.get("manager_id", "")
        mgr_tok = self.app.db.get("manager_token", "")
        if not (mgr_id and mgr_tok):
            ui.toast(self.app, "Нет данных руководителя", "err"); return
        self.app.sync_client.send_async("archive_employee", mgr_id, mgr_tok, self.emp["employee_id"],
                                        callback=lambda r, n=name: self.app.sync_queue.put(("archive_emp", r, n)))

    def unarchive_employee(self):
        if not self.archived: return
        name = str(self._meta.get("name") or self.emp.get("name") or "")
        if not messagebox.askyesno("Вернуть сотрудника", f"Вернуть {name} из архива?\nОн снова появится в активном списке."):
            return
        mgr_id = self.app.db.get("manager_id", "")
        mgr_tok = self.app.db.get("manager_token", "")
        if not (mgr_id and mgr_tok):
            ui.toast(self.app, "Нет данных руководителя", "err"); return
        self.app.sync_client.send_async("unarchive_employee", mgr_id, mgr_tok, self.emp["employee_id"],
                                        callback=lambda r, n=name: self.app.sync_queue.put(("unarchive_emp", r, n)))

    def on_archive_result(self, result, name):
        if result.get("ok"):
            ui.toast(self.app, f"Сотрудник {name} архивирован")
            self.app.close_employee_view()
        else:
            ui.toast(self.app, f"Ошибка архивации: {result.get('error')}", "err")

    def on_unarchive_result(self, result, name):
        if result.get("ok"):
            ui.toast(self.app, f"Сотрудник {name} возвращён из архива")
            self.app.close_employee_view()
        else:
            ui.toast(self.app, f"Ошибка разархивации: {result.get('error')}", "err")

    def _build_hist_tab(self):
        root = self.tab_hist
        root.rowconfigure(0, weight=1)
        root.columnconfigure(1, weight=1)
        side = Card(root, "Месяцы")
        side.grid(row=0, column=0, sticky="nsw", pady=6, padx=(0, 10))
        self.lst_months = tk.Listbox(side.body, width=22, font=F_BODY, bd=0, bg=T["white"], fg=T["text"], relief="flat",
                                     highlightthickness=1, highlightbackground=T["border"], selectbackground=T["accent"],
                                     selectforeground="white", activestyle="none")
        self.lst_months.pack(fill="both", expand=True, ipady=4)
        self.lst_months.bind("<<ListboxSelect>>", self._hist_pick)
        right = tk.Frame(root, bg=T["bg"])
        right.grid(row=0, column=1, sticky="nsew", pady=6)
        right.rowconfigure(0, weight=3)
        right.rowconfigure(1, weight=2)
        right.columnconfigure(0, weight=1)
        main = Card(right, "Записи месяца")
        main.grid(row=0, column=0, sticky="nsew")
        cols = ("date", "wd", "time", "hours", "works", "total")
        titles = ("Дата", "День", "Время", "Часы", "Работы", "Итого, ₽")
        self.htree = ttk.Treeview(main.body, columns=cols, show="headings")
        for c, t, w in zip(cols, titles, HIST_WIDTHS_MGR):
            self.htree.heading(c, text=t)
            self.htree.column(c, width=w, anchor="center" if c != "works" else "w", stretch=(c == "works"))
        vs = tk.Scrollbar(main.body, orient="vertical", command=self.htree.yview)
        self.htree.configure(yscrollcommand=vs.set)
        self.htree.pack(side="left", fill="both", expand=True)
        vs.pack(side="right", fill="y")
        self.htree.tag_configure("odd", background="#F7FAFD")
        self.htree.tag_configure("wtotal", background="#E3EDF7", font=F_BODY_B)
        self.htree.tag_configure("mtotal", background="#C9DFF2", font=(FONT, ui.px(11), "bold"))
        payc = Card(right, "Выплаты зарплаты (обобщённо)")
        payc.grid(row=1, column=0, sticky="nsew", pady=(10, 0))
        pcols = ("week", "pdate", "sig", "sum")
        ptitles = ("Неделя", "Дата получения", "Подпись", "Сумма, ₽")
        pwidths = (220, 140, 90, 140)
        self.ptree = ttk.Treeview(payc.body, columns=pcols, show="headings", height=5)
        for c, t, w in zip(pcols, ptitles, pwidths):
            self.ptree.heading(c, text=t)
            self.ptree.column(c, width=w, anchor="center")
        self.ptree.pack(fill="both", expand=True)
        self.ptree.tag_configure("paid", foreground=APPROVED_COLOR, font=F_BODY_B)

    def _hist_pick(self, _e):
        sel = self.lst_months.curselection()
        if not sel: return
        y, m = self._months[sel[0]].split("-")
        self._fill_history(dt.date(int(y), int(m), 1))

    def refresh_hist(self):
        months = sorted({d[:7] for d in self.state.keys()}, reverse=True)
        cur = self.current.strftime("%Y-%m")
        if cur not in months: months = [cur] + months
        self.lst_months.delete(0, "end")
        self._months = months
        for m in months:
            y, mm = m.split("-")
            self.lst_months.insert("end", "  %s %s" % (MONTHS_RU[int(mm) - 1], y))
        if cur in months:
            i = months.index(cur)
            self.lst_months.selection_clear(0, "end")
            self.lst_months.selection_set(i)
        self._fill_history(self.current)
        self.ptree.delete(*self.ptree.get_children())
        for week_id in sorted(self.payments.keys(), reverse=True):
            pay = self.payments[week_id]
            try: monday = dt.date.fromisoformat(week_id)
            except ValueError: continue
            t = Totals([self.state[d]["entry"] for d in self.state if week_start(self.state[d]["entry"].date_obj).isoformat() == week_id])
            self.ptree.insert("", "end", tags=("paid",) if pay["confirmed"] else (), values=(
                week_title(monday), _fmt_date_ru(pay["payment_date"]) or "—", "✓" if pay["confirmed"] else "—", fmt_money(t.total_pay)))

    def _fill_history(self, anchor):
        self.htree.delete(*self.htree.get_children())
        a, b = month_range(anchor)
        days = [self.state[d]["entry"] for d in sorted(self.state.keys()) if a.isoformat() <= d <= b.isoformat()]
        wk_buf, i = [], 0
        for e in days:
            d = e.date_obj
            if not e.is_empty:
                rec = self.state.get(e.date) or {}
                self.htree.insert("", "end", tags=("odd",) if i % 2 else (), values=(
                    "%02d.%02d.%d" % (d.day, d.month, d.year), ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"][d.weekday()],
                    "%s — %s" % (fmt_time(e.start), fmt_time(e.end)) if e.start is not None and e.end is not None else "—",
                    fmt_hm_short(e.work_min),
                    (e.works.replace("\n", " ")[:150] or "—") + ("  ✓" if rec.get("approved_at") else ""),
                    fmt_money(e.total_pay)))
                i += 1
            wk_buf.append(e)
            if d.weekday() == 6 or d == b:
                t = Totals(wk_buf)
                if t.worked_days:
                    self.htree.insert("", "end", tags=("wtotal",), values=(
                        "", "", "", fmt_hm_short(t.work_min), "Итого за неделю • дней: %d" % t.worked_days, fmt_money(t.total_pay)))
                wk_buf = []
        mt = Totals(days)
        self.htree.insert("", "end", tags=("mtotal",), values=(
            "", "", "", fmt_hm_short(mt.work_min), "ИТОГО ЗА %s • дней: %d" % (month_title(anchor).upper(), mt.worked_days), fmt_money(mt.total_pay)))
        self.htree.insert("", "end", tags=("mtotal",), values=(
            "", "", "", "",
            "из них: оплата %s + доп %s + премия %s − штраф %s" % (fmt_money(mt.day_pay), fmt_money(mt.extra_pay), fmt_money(mt.bonus), fmt_money(mt.penalty)), ""))

    def _build_set_tab(self):
        root = self.tab_set
        root.columnconfigure(0, weight=1)
        c = Card(root, "Данные сотрудника (с сервера, только чтение)")
        c.grid(row=0, column=0, sticky="new", pady=6)
        self.set_labels = {}
        for key, label in (("name", "Ф. И. О."), ("birth", "Дата рождения"), ("eid", "ID сотрудника"),
                           ("dev", "Устройства"), ("rate", "Ставка из последних записей")):
            r = tk.Frame(c.body, bg=T["surface"])
            r.pack(fill="x", pady=4)
            tk.Label(r, text=label + ":", bg=T["surface"], fg=T["text_muted"], font=F_BODY, width=30, anchor="w").pack(side="left")
            v = tk.Label(r, text="—", bg=T["surface"], fg=T["text"], font=F_BODY_B, anchor="w")
            v.pack(side="left", padx=(10, 0))
            self.set_labels[key] = v
        tk.Label(c.body, text="Ставки и значения по умолчанию редактирует сам сотрудник на своём устройстве. Здесь они отображаются для контроля.",
                 bg=T["surface"], fg=T["text_muted"], font=F_SMALL, wraplength=720, justify="left").pack(anchor="w", pady=(12, 0))
        c2 = Card(root, "Отчёты и копии по сотруднику")
        c2.grid(row=1, column=0, sticky="new", pady=6)
        b2 = c2.body
        self.f_org = Field(b2, "Организация / участок (подставляется в отчёты)", width=30, justify="left")
        self.f_org.set(self.app.db.get("org_" + str(self.emp.get("employee_id", "")), ""))
        self.f_org.var.trace_add("write",
                                 lambda *a: self.app.db.set("org_" + str(self.emp.get("employee_id", "")),
                                                            self.f_org.get().strip()))
        self.f_org.pack(fill="x", pady=(0, 8))
        row1 = tk.Frame(b2, bg=T["surface"])
        row1.pack(fill="x", pady=3)
        ttk.Button(row1, text="Excel: неделя", style="Ghost.TButton", command=lambda: self.export_employee("week", "xlsx")).pack(side="left")
        ttk.Button(row1, text="PDF: неделя", style="Ghost.TButton", command=lambda: self.export_employee("week", "pdf")).pack(side="left", padx=(8, 0))
        ttk.Button(row1, text="Карточка за месяц (PDF)", style="Accent.TButton", command=lambda: self.export_employee("month", "pdf")).pack(side="left", padx=(8, 0))
        row2 = tk.Frame(b2, bg=T["surface"])
        row2.pack(fill="x", pady=3)
        ttk.Button(row2, text="Excel: месяц", style="Ghost.TButton", command=lambda: self.export_employee("month", "xlsx")).pack(side="left")
        ttk.Button(row2, text="Сохранить копию сотрудника (.json)", style="Ghost.TButton", command=self.save_employee_copy).pack(side="left", padx=(8, 0))
        ttk.Button(row2, text="Обновить данные с сервера", style="Ghost.TButton", command=self.request_state).pack(side="left", padx=(8, 0))
        ttk.Button(row2, text="Открыть папку с данными", style="Ghost.TButton", command=self.open_data_folder).pack(side="left", padx=(8, 0))
        ttk.Button(row2, text="Показать токен сотрудника", style="Ghost.TButton", command=self.show_emp_token).pack(side="left", padx=(8, 0))
        if self.archived:
            ttk.Button(row2, text="Вернуть сотрудника из архива", style="Accent.TButton", command=self.unarchive_employee).pack(side="left", padx=(8, 0))
        else:
            ttk.Button(row2, text="Архивировать сотрудника", style="Danger.TButton", command=self.archive_employee).pack(side="left", padx=(8, 0))

    def export_employee(self, period, fmt):
        name = str(self._meta.get("name") or self.emp.get("name") or "")
        if period == "week":
            a, b = week_range(self.current)
            title = "Неделя %s — %s" % (week_title(self.current), name)
            fname = "tabel_nedelya_%s_%s" % (a.isoformat(), self.emp.get("employee_id", "")[:8])
        else:
            a, b = month_range(self.current)
            title = ("Карточка учёта рабочего времени и выплат\nза %s — %s"
                     % (month_title(self.current), name))
            fname = "tabel_%s_%s" % (self.current.strftime("%Y-%m"), self.emp.get("employee_id", "")[:8])
        days = self._state_days_range(a, b)
        ext = ".xlsx" if fmt == "xlsx" else ".pdf"
        path = filedialog.asksaveasfilename(defaultextension=ext, initialfile=fname + ext, filetypes=[(ext[1:].upper(), "*" + ext)])
        if not path: return
        meta = {"employee": name, "organization": self.f_org.get().strip(),
                "rate": str(days[-1].rate) if days else "250",
                "period": period, "received": self._received_map(a, b)}
        try:
            if fmt == "xlsx": reports.export_xlsx(path, title, days, meta)
            else:
                _ensure_pdf_fonts()
                reports.export_pdf(path, title, days, meta)
        except ImportError as ex:
            messagebox.showerror("Нет библиотеки", str(ex)); return
        ui.toast(self.app, "Файл сохранён")
        if messagebox.askyesno("Готово", "Файл сохранён.\nОткрыть его сейчас?"):
            try: os.startfile(path)
            except AttributeError: os.system('xdg-open "%s"' % path)

    def save_employee_copy(self):
        path = filedialog.asksaveasfilename(defaultextension=".json", filetypes=[("Копия сотрудника", "*.json")],
                                            initialfile="employee_%s.json" % self.emp.get("employee_id", "")[:8])
        if not path: return
        data = {"app": "Табель 2.0", "format_version": 1,
                "employee": str(self._meta.get("name") or self.emp.get("name") or ""),
                "employee_id": self.emp.get("employee_id", ""),
                "exported": dt.datetime.now().isoformat(timespec="seconds"),
                "days": [self.state[d]["entry"].to_dict() for d in sorted(self.state.keys())]}
        with open(path, "w", encoding="utf-8") as f: json.dump(data, f, ensure_ascii=False, indent=2)
        ui.toast(self.app, "Копия сотрудника сохранена")

    def open_data_folder(self):
        folder = os.path.dirname(self.app.db.path)
        try: os.startfile(folder)
        except AttributeError: os.system('xdg-open "%s"' % folder)

    def show_emp_token(self):
        tok = str((self._meta or {}).get("employee_token") or "")
        if tok: TokenDialog(self.app, tok)
        else: ui.toast(self.app, "Сервер не вернул токен: обновите code.gs (строка employee_token в fetch_employee_state)", "warn")

    def refresh_set(self):
        meta = self._meta or {}
        self.set_labels["name"].config(text=str(meta.get("name") or self.emp.get("name") or ""))
        self.set_labels["birth"].config(text=_fmt_date_ru(meta.get("birth_date")) or "—")
        self.set_labels["eid"].config(text=str(self.emp.get("employee_id", "")))
        win_d = "привязан" if meta.get("win_device_id") else "не привязан"
        and_d = "привязан" if meta.get("android_device_id") else "не привязан"
        self.set_labels["dev"].config(text="Компьютер: %s   •   Телефон: %s" % (win_d, and_d))
        rates = [rec["entry"].rate for rec in self.state.values() if rec["entry"].rate]
        self.set_labels["rate"].config(text=(fmt_money(rates[-1]) + " / час") if rates else "—")

    def _on_tab(self, _e):
        try: tab = self.nb.index(self.nb.select())
        except Exception: return
        if tab == 0: self.refresh_week()
        elif tab == 1: self.refresh_hist()

if __name__ == "__main__":
    _enable_dpi_awareness()
    App().mainloop()
