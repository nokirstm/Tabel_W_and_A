# -*- coding: utf-8 -*-
"""
Табель 2.0 — учёт рабочего времени и выплат.
Android-версия (Kivy). Собирается в .apk через buildozer.
Использует то же ядро расчётов, что и Windows-версия: core/timecard_core.py
ВЕРСИЯ 2.0.0 - синхронизация с сервером, защиты экрана дня, всеядный ввод,
безопасная починка софт-клавиатуры
"""
import os
import sys
import threading
import datetime as dt

HERE = os.path.dirname(os.path.abspath(__file__))
# Always use Android's own model, including when testing from the repository root.
if HERE in sys.path:
    sys.path.remove(HERE)
sys.path.insert(0, HERE)

from kivy.config import Config
if not os.environ.get("ANDROID_ARGUMENT"):
    Config.set("graphics", "width", "412")
    Config.set("graphics", "height", "870")

from kivy.app import App
from kivy.core.text import LabelBase
from kivy.core.window import Window
from kivy.metrics import dp, sp
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.floatlayout import FloatLayout
from kivy.uix.gridlayout import GridLayout
from kivy.uix.label import Label
from kivy.uix.button import Button
from kivy.uix.textinput import TextInput
from kivy.uix.scrollview import ScrollView
from kivy.uix.screenmanager import ScreenManager, Screen, SlideTransition
from kivy.uix.popup import Popup
from kivy.graphics import Color, RoundedRectangle, Rectangle, Line
from kivy.clock import Clock
from kivy.utils import get_color_from_hex as hexc

from timecard_core import (THEME as T, DayEntry, Storage, Totals, WEEKDAYS_RU,
    WEEKDAYS_RU_SHORT, MONTHS_RU, parse_time, parse_duration,
    fmt_time, fmt_hm, fmt_hm_short, fmt_money,
    week_range, week_start, week_title, month_title, month_range)
import reports

# Android system document picker for backups. No FileProvider is needed.
try:
    from android import activity as android_activity
except ImportError:
    android_activity = None

# === СИНХРОНИЗАЦИЯ С СЕРВЕРОМ ===
try:
    from sync_client import SyncClient
    SYNC_AVAILABLE = True
except ImportError:
    SYNC_AVAILABLE = False

# Адрес и токен сервера не хранятся в репозитории: sync_config.json в приватной
# папке → переменные окружения → sync_secret.py, созданный при сборке.
try:
    from sync_config import load_sync_config
    SYNC_API_URL, SYNC_API_TOKEN = load_sync_config()
except Exception:
    SYNC_API_URL, SYNC_API_TOKEN = "", ""
if not (SYNC_API_URL and SYNC_API_TOKEN):
    SYNC_AVAILABLE = False

# Клавиатура уменьшает окно вместо перекрытия поля. Выставляется ОДИН раз здесь:
# переприсваивание режима на каждом фокусе перезапускает соединение IME.
Window.softinput_mode = "resize"

C = {k: hexc(v) for k, v in T.items()}

# --- шрифты с кириллицей ---
for name, fn in (("Regular", "DejaVuSans.ttf"), ("Bold", "DejaVuSans-Bold.ttf")):
    for base in (os.path.join(HERE, "assets"), HERE,
                 "/usr/share/fonts/truetype/dejavu"):
        f = os.path.join(base, fn)
        if os.path.exists(f):
            LabelBase.register(name=name, fn_regular=f)
            break
    else:
        LabelBase.register(name=name, fn_regular=LabelBase.default_font_paths[0]
            if hasattr(LabelBase, "default_font_paths") else "Roboto")

FONT = "Regular"
FONTB = "Bold"


# ---------------------------------------------------------------- базовые виджеты
class Card(BoxLayout):
    def __init__(self, title=None, bg=None, radius=14, **kw):
        kw.setdefault("orientation", "vertical")
        kw.setdefault("padding", [dp(14), dp(12), dp(14), dp(12)])
        kw.setdefault("spacing", dp(8))
        kw.setdefault("size_hint_y", None)
        super().__init__(**kw)
        self._collapsed = False
        self._bg = bg or C["surface"]
        with self.canvas.before:
            self._c = Color(*self._bg)
            self._r = RoundedRectangle(radius=[dp(radius)])
        self.bind(pos=self._sync, size=self._sync)
        if title:
            self.add_widget(TLabel(title, font=FONTB, size=17, color=C["accent_dark"],
                height=dp(26)))
        self._auto_h = self.setter("height")
        self.bind(minimum_height=self._auto_h)

    def collapse(self, show):
        """Свернуть/развернуть панель (для полей под галочкой)."""
        self._collapsed = not show
        if show:
            self.opacity = 1
            self.disabled = False
            self.bind(minimum_height=self._auto_h)
            self.height = self.minimum_height
        else:
            self.unbind(minimum_height=self._auto_h)
            self.opacity = 0
            self.disabled = True
            self.height = 0

    def on_touch_down(self, touch):
        if self._collapsed:
            return False
        return super().on_touch_down(touch)

    def on_touch_move(self, touch):
        if self._collapsed:
            return False
        return super().on_touch_move(touch)

    def on_touch_up(self, touch):
        if self._collapsed:
            return False
        return super().on_touch_up(touch)

    def _sync(self, *_):
        self._r.pos = self.pos
        self._r.size = self.size


class TLabel(Label):
    def __init__(self, text="", size=15, color=None, font=FONT, halign="left",
                 height=None, bold=False, **kw):
        super().__init__(text=text, font_size=sp(size), font_name=font,
            color=color or C["text"], halign=halign, valign="middle",
            size_hint_y=None, **kw)
        self._fixed = height
        self.bind(width=lambda *a: setattr(self, "text_size", (self.width, None)))
        self.bind(texture_size=self._resize)
        if height:
            self.height = height

    def _resize(self, *_):
        if not self._fixed:
            self.height = self.texture_size[1] + dp(2)


class TInput(TextInput):
    def __init__(self, hint="", numeric=False, height=48, multiline=False,
                 date_mask=False, **kw):
        super().__init__(
            hint_text=hint, multiline=multiline,
            background_normal="", background_active="", background_color=C["white"],
            foreground_color=C["text"], cursor_color=C["accent"],
            hint_text_color=C["text_muted"], font_name=FONT, font_size=sp(17),
            padding=[dp(10), dp(12)], size_hint_y=None, height=dp(height),
            input_type="number" if (numeric or date_mask) else "text",
            write_tab=False, **kw)
        self._date_mask = date_mask
        with self.canvas.after:
            self._c = Color(*C["border"])
            self._l = Line(width=1.2)
        self.bind(pos=self._sync, size=self._sync, focus=self._focus)
        if date_mask:
            self.input_filter = self._date_filter
            self.bind(focus=self._date_focus)

    def _sync(self, *_):
        self._l.rounded_rectangle = (self.x, self.y, self.width, self.height, dp(8))

    def _focus(self, _w, val):
        self._c.rgba = C["accent"] if val else C["border"]
        if val:
            self._scroll_into_view()

    def _scroll_into_view(self, *_):
        """Подводит поле в видимую область после открытия клавиатуры (resize)."""
        sv = self.parent
        while sv is not None and not isinstance(sv, ScrollView):
            sv = sv.parent
        if sv is None:
            return
        Clock.schedule_once(lambda *_a: sv.scroll_to(self, padding=dp(12)), 0.3)

    def on_touch_down(self, touch):
        if self.disabled or not self.collide_point(*touch.pos):
            return super().on_touch_down(touch)
        if not self.focus:
            app = App.get_running_app()
            root = getattr(app, "root", None) if app else None
            if root is not None:
                for w in root.walk():
                    if isinstance(w, TextInput) and w.focus:
                        w.focus = False
        return super().on_touch_down(touch)

    # --- маска даты: цифры во время ввода, дд.мм.гггг при потере фокуса ---
    def _date_filter(self, value, from_undo=False):
        return "".join(ch for ch in value if ch.isdigit())

    def _date_focus(self, _w, val):
        if not val:
            self._date_commit()

    def _date_commit(self):
        digits = "".join(ch for ch in self.text if ch.isdigit())[:8]
        if len(digits) > 4:
            fmt = digits[:2] + "." + digits[2:4] + "." + digits[4:]
        elif len(digits) > 2:
            fmt = digits[:2] + "." + digits[2:]
        else:
            fmt = digits
        if fmt != self.text:
            self.text = fmt
            self.cursor = len(fmt)


class FlatButton(Button):
    def __init__(self, text, bg=None, fg=None, height=50, size=16, font=FONTB,
                 radius=10, **kw):
        super().__init__(text=text, background_normal="", background_down="",
            background_color=(0, 0, 0, 0), color=fg or C["white"],
            font_name=font, font_size=sp(size),
            size_hint_y=None, height=dp(height), **kw)
        self._bg = bg or C["accent"]
        with self.canvas.before:
            self._c = Color(*self._bg)
            self._r = RoundedRectangle(radius=[dp(radius)])
        self.bind(pos=self._sync, size=self._sync, state=self._st)

    def _sync(self, *_):
        self._r.pos, self._r.size = self.pos, self.size

    def _st(self, _w, st):
        r, g, b, a = self._bg
        k = 0.86 if st == "down" else 1.0
        self._c.rgba = (r * k, g * k, b * k, a)


class Toggle(BoxLayout):
    """Галочка: квадрат + подпись, вся строка кликабельна."""
    def __init__(self, text, on_toggle=None, bg=None, **kw):
        super().__init__(orientation="horizontal", size_hint_y=None,
                         height=dp(46), spacing=dp(10), **kw)
        self.active = False
        self.on_toggle = on_toggle
        self.box = Label(text="", size_hint=(None, None), size=(dp(26), dp(26)),
                         pos_hint={"center_y": 0.5}, font_name=FONTB,
                         font_size=sp(16), color=C["white"])
        with self.box.canvas.before:
            self._bc = Color(*C["white"])
            self._br = RoundedRectangle(radius=[dp(6)])
            self._lc = Color(*C["border"])
            self._ln = Line(width=1.4)
        self.box.bind(pos=self._sync, size=self._sync)
        self.mark = TLabel("", size=17, font=FONTB, color=C["white"],
                           halign="center", height=dp(26))
        self.mark.size_hint_x = None
        self.mark.width = dp(0)
        self.lbl = TLabel(text, size=15, font=FONTB)
        self.add_widget(self.box)
        self.add_widget(self.lbl)
        self.bind(on_touch_down=self._touch)

    def _sync(self, *_):
        self._br.pos, self._br.size = self.box.pos, self.box.size
        self._ln.rounded_rectangle = (self.box.x, self.box.y, self.box.width,
                                      self.box.height, dp(6))

    def _touch(self, _w, touch):
        if self.disabled:
            return False
        if self.collide_point(*touch.pos):
            self.set(not self.active)
            if self.on_toggle:
                self.on_toggle(self.active)
            return True
        return False

    def set(self, val):
        self.active = bool(val)
        self._bc.rgba = C["accent"] if self.active else C["white"]
        self._lc.rgba = C["accent_dark"] if self.active else C["border"]
        self.box.text = "\u2713" if self.active else ""
        self.lbl.color = C["accent_dark"] if self.active else C["text"]

    def get(self):
        return self.active


class Row(BoxLayout):
    def __init__(self, left, right, bold=False, color=None, size=15, **kw):
        super().__init__(orientation="horizontal", size_hint_y=None,
            height=dp(26), **kw)
        a = TLabel(left, size=size, font=FONTB if bold else FONT,
            color=color or C["text"], height=dp(26))
        b = TLabel(right, size=size, font=FONTB, halign="right",
            color=color or C["text"], height=dp(26))
        self.add_widget(a)
        self.add_widget(b)
        self.value = b


def field(label, hint="", numeric=False, on_text=None, height=48, date_mask=False):
    """Подпись + поле ввода в вертикальной коробке."""
    box = BoxLayout(orientation="vertical", size_hint_y=None,
        height=dp(height + 20), spacing=dp(2))
    box.add_widget(TLabel(label, size=12, color=C["text_muted"], height=dp(18)))
    inp = TInput(hint=hint, numeric=numeric, height=height, date_mask=date_mask)
    if on_text:
        inp.bind(text=lambda *a: on_text())
    box.add_widget(inp)
    box.input = inp
    return box


def toast(text, kind="ok"):
    from kivy.animation import Animation
    col = {"ok": C["ok"], "warn": C["warn"], "err": C["danger"]}.get(kind, C["ok"])
    lbl = Label(text=text, font_name=FONTB, font_size=sp(14), color=C["white"],
        size_hint=(None, None), padding=(dp(18), dp(12)))
    lbl.texture_update()
    lbl.size = (lbl.texture_size[0] + dp(36), lbl.texture_size[1] + dp(24))
    with lbl.canvas.before:
        Color(*col)
        r = RoundedRectangle(radius=[dp(10)])
    lbl.bind(pos=lambda *a: setattr(r, "pos", lbl.pos),
        size=lambda *a: setattr(r, "size", lbl.size))
    lbl.pos = (Window.width / 2 - lbl.width / 2, dp(90))
    Window.add_widget(lbl)
    Animation(opacity=0, duration=0.6, t="in_quad").start(lbl)
    Clock.schedule_once(lambda *_: Window.remove_widget(lbl), 2.2)


def _restart_soft_keyboard():
    """Пересоздаёт связь софт-клавиатуры с окном.
    Вызывать ТОЛЬКО когда ни одно поле Kivy не держит фокус: после возврата
    из внешних окон и после закрытия нативного редактора."""
    if not os.environ.get("ANDROID_ARGUMENT"):
        return
    try:
        from jnius import autoclass
        activity = autoclass("org.kivy.android.PythonActivity").mActivity
        Context = autoclass("android.content.Context")
        imm = activity.getSystemService(Context.INPUT_METHOD_SERVICE)
        view = activity.getCurrentFocus()
        if view is None:
            view = activity.getWindow().getDecorView()
        imm.restartInput(view)
    except Exception:
        pass


def _format_date_digits(digits):
    """Форматирует строку цифр в дд.мм.гггг (без валидации)."""
    digits = "".join(ch for ch in digits if ch.isdigit())[:8]
    if len(digits) > 4:
        return digits[:2] + "." + digits[2:4] + "." + digits[4:]
    elif len(digits) > 2:
        return digits[:2] + "." + digits[2:]
    return digits


# ------------------------------------------------------------------ экран ДЕНЬ
class DayScreen(Screen):
    def __init__(self, app, **kw):
        super().__init__(name="day", **kw)
        self.app = app
        self._loading = False
        self._load_ok = True
        self._report_shown = False
        self._editor_busy = False
        self._editor_target = "works"
        self._editor_date = None
        self._native_editor = None

        root = BoxLayout(orientation="vertical")
        self.add_widget(root)

        # навигация по дате
        nav = BoxLayout(size_hint_y=None, height=dp(58), padding=[dp(8), dp(6)],
                        spacing=dp(6))
        with nav.canvas.before:
            Color(*C["surface"])
            nr = Rectangle()
        nav.bind(pos=lambda *a: setattr(nr, "pos", nav.pos),
                 size=lambda *a: setattr(nr, "size", nav.size))
        nav.add_widget(FlatButton("<", bg=C["accent_dark"], height=44, size=18,
                                  size_hint_x=None, width=dp(52),
                                  on_release=lambda *_: self.shift(-1)))
        mid = BoxLayout(orientation="vertical")
        self.l_wd = TLabel("", size=17, font=FONTB, color=C["accent_dark"],
                           halign="center", height=dp(24))
        self.l_dt = TLabel("", size=13, color=C["text_muted"], halign="center",
                           height=dp(20))
        mid.add_widget(self.l_wd)
        mid.add_widget(self.l_dt)
        nav.add_widget(mid)
        nav.add_widget(FlatButton(">", bg=C["accent_dark"], height=44, size=18,
                                  size_hint_x=None, width=dp(52),
                                  on_release=lambda *_: self.shift(1)))
        nav.add_widget(FlatButton("сег.", bg=C["surface_alt"], fg=C["text"], height=44,
                                  size=13, size_hint_x=None, width=dp(54),
                                  on_release=lambda *_: self.load(dt.date.today())))
        root.add_widget(nav)

        sc = ScrollView(do_scroll_x=False)
        body = BoxLayout(orientation="vertical", size_hint_y=None,
                         padding=[dp(10), dp(10)], spacing=dp(10))
        body.bind(minimum_height=body.setter("height"))
        sc.add_widget(body)
        root.add_widget(sc)

        # --- время работы ---
        c1 = Card("Время работы")
        gr = BoxLayout(size_hint_y=None, height=dp(70), spacing=dp(10))
        self.f_start = field("Начало работы", "8:00", True, self.recalc)
        self.f_end = field("Конец работы", "17:15", True, self.recalc)
        gr.add_widget(self.f_start)
        gr.add_widget(self.f_end)
        c1.add_widget(gr)
        self.t_lunch = Toggle("Был обед (вычесть из времени)", self._lunch)
        c1.add_widget(self.t_lunch)
        self.lunch_box = Card(bg=C["surface_alt"], radius=10, padding=[dp(10)] * 4)
        lg = BoxLayout(size_hint_y=None, height=dp(70), spacing=dp(8))
        self.f_lunch = field("Обед, минут", "60", True, self.recalc)
        lg.add_widget(self.f_lunch)
        qb = BoxLayout(orientation="vertical", spacing=dp(4), size_hint_x=None,
                       width=dp(150))
        qb.add_widget(TLabel("быстро", size=11, color=C["text_muted"], height=dp(16)))
        qr = BoxLayout(spacing=dp(4), size_hint_y=None, height=dp(44))
        for m in ("30", "45", "60"):
            qr.add_widget(FlatButton(m, bg=C["accent_light"], fg=C["accent_dark"],
                                     height=44, size=13, font=FONT,
                                     on_release=lambda _b, v=m: self._set_lunch(v)))
        qb.add_widget(qr)
        lg.add_widget(qb)
        self.lunch_box.add_widget(lg)
        c1.add_widget(self.lunch_box)
        body.add_widget(c1)

        # --- работы ---
        c3 = Card("Объём и качество произведённых работ")
        self._works_text = ""
        self._extra_works_text = ""
        self.lbl_works = FlatButton("что делал на работе…", height=130,
                                    bg=C["white"], fg=C["text"], size=15, font=FONT,
                                    halign="left", valign="top", padding=(dp(12), dp(12)),
                                    on_release=lambda *_: self._open_works_editor())
        self.lbl_works.bind(size=lambda w, size: setattr(w, "text_size", (size[0]-dp(24), size[1]-dp(24))))
        c3.add_widget(self.lbl_works)
        self.btn_works = FlatButton("✎  Редактировать описание работ",
                                    bg=C["surface_alt"], fg=C["accent_dark"],
                                    height=42, size=14, font=FONT,
                                    on_release=lambda *_: self._open_works_editor())
        c3.add_widget(self.btn_works)
        body.add_widget(c3)

        # --- дополнительные работы ---
        c4 = Card("Дополнительные работы")
        self.t_extra = Toggle("Были дополнительные работы", self._extra)
        c4.add_widget(self.t_extra)
        self.extra_box = Card(bg=C["surface_alt"], radius=10, padding=[dp(10)] * 4)
        g1 = BoxLayout(size_hint_y=None, height=dp(70), spacing=dp(8))
        self.f_xstart = field("Начало доп.", "10:00", True, self.recalc)
        self.f_xend = field("Конец доп.", "16:30", True, self.recalc)
        g1.add_widget(self.f_xstart)
        g1.add_widget(self.f_xend)
        self.extra_box.add_widget(g1)
        self.f_xrate = field("Ставка доп. работ, ₽/час", "250", True, self.recalc)
        self.extra_box.add_widget(self.f_xrate)
        self.t_xfixed = Toggle("Оплата фиксированной суммой", lambda *_: self.recalc())
        self.extra_box.add_widget(self.t_xfixed)
        self.f_xfixed = field("Сумма за доп. работы, ₽", "0", True, self.recalc)
        self.extra_box.add_widget(self.f_xfixed)
        self.lbl_xworks = FlatButton("описание доп. работ…", height=100,
                                     bg=C["white"], fg=C["text_muted"], size=15,
                                     font=FONT, halign="left", valign="top",
                                     padding=(dp(12), dp(12)),
                                     on_release=lambda *_: self._open_extra_works_editor())
        self.lbl_xworks.bind(size=lambda w, size: setattr(
            w, "text_size", (size[0] - dp(24), size[1] - dp(24))))
        self.extra_box.add_widget(self.lbl_xworks)
        self.btn_xworks = FlatButton("✎  Редактировать описание доп. работ",
                                     bg=C["surface_alt"], fg=C["accent_dark"],
                                     height=42, size=14, font=FONT,
                                     on_release=lambda *_: self._open_extra_works_editor())
        self.extra_box.add_widget(self.btn_xworks)
        c4.add_widget(self.extra_box)
        body.add_widget(c4)

        # --- премия ---
        c5 = Card("Премия")
        self.f_bonus = field("Разовая сумма за день, ₽", "0", True, self.recalc)
        c5.add_widget(self.f_bonus)
        body.add_widget(c5)

        # --- штраф (вводит работник, вычитается из итога) ---
        c6 = Card("Штраф")
        self.t_penalty = Toggle("Был штраф", self._penalty)
        c6.add_widget(self.t_penalty)
        self.penalty_box = Card(bg=C["surface_alt"], radius=10, padding=[dp(10)] * 4)
        self.f_penalty = field("Сумма штрафа, ₽", "0", True, self.recalc)
        self.penalty_box.add_widget(self.f_penalty)
        c6.add_widget(self.penalty_box)
        body.add_widget(c6)

        # --- расчёт ---
        c2 = Card("Расчёт за день", bg=C["accent_light"])
        self.r_hours = Row("Отработано (основное)", "0 ч 00 мин", bold=True,
                           color=C["accent_dark"])
        self.r_xhours = Row("Дополнительно", "0 ч 00 мин", color=C["accent_dark"])
        self.r_pay = Row("Оплата за день", "0 ₽")
        self.r_xpay = Row("Доп. работы", "0 ₽")
        self.r_bonus = Row("Премия", "0 ₽")
        self.r_penalty = Row("Штраф", "0 ₽")
        for r in (self.r_hours, self.r_xhours, self.r_pay, self.r_xpay,
                  self.r_bonus, self.r_penalty):
            c2.add_widget(r)
        self.r_total = Row("ИТОГО ЗА ДЕНЬ", "0 ₽", bold=True, size=19, color=C["ok"])
        self.r_total.height = dp(34)
        c2.add_widget(self.r_total)
        body.add_widget(c2)

        # --- кнопки ---
        body.add_widget(FlatButton("СОХРАНИТЬ ДЕНЬ", height=56, size=17,
                                   on_release=lambda *_: self.save()))
        br = BoxLayout(size_hint_y=None, height=dp(46), spacing=dp(8))
        br.add_widget(FlatButton("По умолчанию", bg=C["surface_alt"], fg=C["text"],
                                 height=46, size=13, font=FONT,
                                 on_release=lambda *_: self.defaults()))
        br.add_widget(FlatButton("Очистить день", bg=hexc("#E7D3D1"), fg=C["danger"],
                                 height=46, size=13, font=FONT,
                                 on_release=lambda *_: self.clear()))
        body.add_widget(br)
        body.add_widget(TLabel("", height=dp(10)))

        self.body = body
        self._panels_visible = {"lunch": True, "extra": True}
        self._hide_panels()
        self.penalty_box.collapse(False)

    # -- показ/скрытие панелей --
    def _hide_panels(self):
        self._toggle_panel("lunch", False)
        self._toggle_panel("extra", False)

    def _toggle_panel(self, which, show):
        w = self.lunch_box if which == "lunch" else self.extra_box
        w.collapse(show)
        self._panels_visible[which] = show

    def _lunch(self, active):
        self._toggle_panel("lunch", active)
        if active and not self.f_lunch.input.text.strip():
            self.f_lunch.input.text = self.app.db.get("default_lunch", "60")
        self.recalc()

    def _set_lunch(self, v):
        self.f_lunch.input.text = v
        self.recalc()

    def _penalty(self, active):
        self.penalty_box.collapse(active)
        self.recalc()

    def _extra(self, active):
        self._toggle_panel("extra", active)
        if active and not self.f_xrate.input.text.strip():
            self.f_xrate.input.text = self.app.db.get("extra_rate", "250")
        self.recalc()

    # -- данные --
    def _open_extra_works_editor(self, *_):
        return self._open_works_editor("extra")

    def _open_works_editor(self, target="works", *_):
        """Open the shared native Android editor for either work description."""
        if target not in ("works", "extra"):
            target = "works"
        try:
            if self._works_locked() or getattr(self, "_editor_busy", False):
                return
        except Exception as ex:
            self._editor_failed(str(ex))
            return
        self._editor_target = target
        self._editor_date = self.app.current
        current = (self._works_text if target == "works"
                   else self._extra_works_text) or ""
        title = ("Описание произведённых работ" if target == "works"
                 else "Описание дополнительных работ")
        # Release any Kivy text field focus before opening the Android window.
        for widget in self.walk():
            if isinstance(widget, TextInput):
                widget.focus = False

        if not os.environ.get("ANDROID_ARGUMENT"):
            content = BoxLayout(orientation="vertical", spacing=dp(8),
                                padding=[dp(10)] * 2)
            inp = TextInput(text=current, hint_text=title, multiline=True,
                            size_hint_y=None, height=dp(220),
                            background_normal="", background_active="",
                            background_color=C["white"], foreground_color=C["text"],
                            font_name=FONT, font_size=sp(16), padding=[dp(8), dp(8)])
            content.add_widget(inp)
            popup = Popup(title=title, content=content, size_hint=(.95, None),
                          height=dp(340))
            row = BoxLayout(size_hint_y=None, height=dp(48), spacing=dp(8))
            def save(*_):
                self._accept_works_text(inp.text, target)
                popup.dismiss()
            row.add_widget(FlatButton("Сохранить", height=44, on_release=save))
            row.add_widget(FlatButton("Отмена", bg=C["surface_alt"],
                                      fg=C["text"], height=44,
                                      on_release=lambda *_: popup.dismiss()))
            content.add_widget(row)
            popup.open()
            return

        self._editor_busy = True
        try:
            from native_editor import NativeEditor
            if self._native_editor is None:
                self._native_editor = NativeEditor()

            def completed(status, value):
                self._editor_busy = False
                Clock.schedule_once(lambda *_: _restart_soft_keyboard(), 0.2)
                if status == "ok":
                    self._accept_works_text(value, target)
                elif status == "error":
                    self._editor_failed(value)

            if not self._native_editor.open(title, current, completed):
                self._editor_busy = False
        except Exception as ex:
            self._editor_failed(str(ex))

    def _works_locked(self):
        return bool(self.app.db.load_day(self.app.current).approved_at or
                    self.app.db.week_received(self.app.current))

    def _editor_failed(self, message):
        self._editor_busy = False
        from kivy.logger import Logger
        Logger.error("WorksEditor: " + message)
        popup = Popup(title="Ошибка редактора", size_hint=(.95, .5),
                      content=TLabel("Не удалось открыть редактор. " + message))
        popup.open()

    def _accept_works_text(self, value, target=None):
        target = target or self._editor_target or "works"
        if target not in ("works", "extra"):
            target = "works"
        if self.app.current != self._editor_date or self._works_locked():
            toast("Дата или статус записи изменились", "warn")
            return
        if target == "extra":
            self._set_extra_works_text(value)
        else:
            self._set_works_text(value)

    def _set_works_text(self, value):
        self._works_text = value or ""
        self.lbl_works.text = (self._works_text if self._works_text.strip()
                               else "что делал на работе…")
        self.lbl_works.color = (C["text"] if self._works_text.strip()
                                else C["text_muted"])
        self.recalc()

    def _set_extra_works_text(self, value):
        self._extra_works_text = value or ""
        self.lbl_xworks.text = (self._extra_works_text
                                if self._extra_works_text.strip()
                                else "описание доп. работ…")
        self.lbl_xworks.color = (C["text"] if self._extra_works_text.strip()
                                 else C["text_muted"])
        self.recalc()

    def collect(self):
        from dataclasses import replace
        loaded = getattr(self, '_loaded_entry', None)
        e = replace(loaded) if loaded and loaded.date == self.app.current.isoformat() else DayEntry(
            date=self.app.current.isoformat(), rate=self.app.db.get_float('rate', 250))
        e.start = parse_time(self.f_start.input.text)
        e.end = parse_time(self.f_end.input.text)
        e.lunch_on = self.t_lunch.get()
        e.lunch_min = parse_duration(self.f_lunch.input.text) if e.lunch_on else 0
        e.works = (self._works_text or '').strip()
        e.extra_on = self.t_extra.get()
        e.extra_start = parse_time(self.f_xstart.input.text)
        e.extra_end = parse_time(self.f_xend.input.text)
        e.extra_works = (self._extra_works_text or "").strip()
        e.extra_use_fixed = self.t_xfixed.get()
        e.extra_rate = _f(self.f_xrate.input.text, self.app.db.get_float("extra_rate", 250))
        e.extra_fixed = _f(self.f_xfixed.input.text, 0)
        e.bonus = _f(self.f_bonus.input.text, 0)
        e.penalty_on = self.t_penalty.get()
        e.penalty = _f(self.f_penalty.input.text, 0) if e.penalty_on else 0
        return e

    def _report(self, where, ex):
        """Показывает текст исключения прямо на экране и дублирует в лог."""
        import traceback
        from kivy.logger import Logger
        Logger.exception("DayScreen.%s failed" % where)
        if not getattr(self, "_report_shown", False):
            self._report_shown = True
            self.app._popup("Ошибка экрана дня: " + where,
                            "%s\n%s" % (ex, traceback.format_exc(limit=4)))

    def recalc(self, *_):
        if self._loading:
            return
        try:
            e = self.collect()
        except Exception as ex:
            self._report("collect", ex)
            return
        self.r_hours.value.text = fmt_hm(e.work_min)
        self.r_xhours.value.text = fmt_hm(e.extra_min)
        self.r_pay.value.text = fmt_money(e.day_pay)
        self.r_xpay.value.text = fmt_money(e.extra_pay)
        self.r_bonus.value.text = fmt_money(e.bonus)
        self.r_penalty.value.text = "-" + fmt_money(e.penalty) if e.penalty else fmt_money(0)
        self.r_total.value.text = fmt_money(e.total_pay)

    def load(self, d):
        self._load_ok = False
        self._report_shown = False
        self._loading = True
        try:
            self.app.current = d
            e = self.app.db.load_day(d)
            self._loaded_entry = e
            self.l_wd.text = WEEKDAYS_RU[d.weekday()]
            self.l_dt.text = "%02d.%02d.%d   •   %s" % (d.day, d.month, d.year,
                                                        week_title(d))
            self.f_start.input.text = fmt_time(e.start) if e.start is not None else ""
            self.f_end.input.text = fmt_time(e.end) if e.end is not None else ""
            self.t_lunch.set(e.lunch_on)
            self._toggle_panel("lunch", e.lunch_on)
            self.f_lunch.input.text = str(e.lunch_min or "")
            self._works_text = e.works or ''
            self.lbl_works.text = e.works if e.works else 'что делал на работе…'
            self.lbl_works.color = C['text'] if e.works else C['text_muted']
            self.t_extra.set(e.extra_on)
            self._toggle_panel("extra", e.extra_on)
            self.f_xstart.input.text = fmt_time(e.extra_start) if e.extra_start is not None else ""
            self.f_xend.input.text = fmt_time(e.extra_end) if e.extra_end is not None else ""
            self.f_xrate.input.text = _num(e.extra_rate)
            self.t_xfixed.set(e.extra_use_fixed)
            self.f_xfixed.input.text = _num(e.extra_fixed) if e.extra_fixed else ""
            self._set_extra_works_text(e.extra_works)
            self.f_bonus.input.text = _num(e.bonus) if e.bonus else ""
            self.t_penalty.set(e.penalty_on)
            self.penalty_box.collapse(e.penalty_on)
            self.f_penalty.input.text = _num(e.penalty) if e.penalty else ""
            self._loading = False
            self._set_locked(bool(e.approved_at) or self.app.db.week_received(d))
            self._load_ok = True
        except Exception as ex:
            self._loading = False
            self._report("load", ex)
        self.recalc()

    def _set_locked(self, locked):
        controls = (self.f_start.input, self.f_end.input, self.f_lunch.input,
                    self.f_xstart.input, self.f_xend.input,
                    self.f_xrate.input, self.f_xfixed.input,
                    self.f_bonus.input, self.f_penalty.input)
        self.lbl_works.disabled = locked
        self.btn_works.disabled = locked
        self.lbl_xworks.disabled = locked
        self.btn_xworks.disabled = locked
        for w in controls:
            w.disabled = locked
        for w in (self.t_lunch, self.t_extra, self.t_xfixed, self.t_penalty):
            w.disabled = locked
        if hasattr(self, "penalty_box"):
            self.penalty_box.disabled = locked or not self.t_penalty.get()

    def shift(self, n):
        self.load(self.app.current + dt.timedelta(days=n))

    def defaults(self):
        self.f_start.input.text = self.app.db.get("default_start", "8:00")
        self.f_end.input.text = self.app.db.get("default_end", "17:00")
        self.recalc()

    def save(self):
        if not getattr(self, "_load_ok", True):
            toast("Экран дня загружен с ошибкой: сохранение заблокировано", "warn")
            return
        e = self.collect()
        if e.start is not None and e.end is None:
            toast("Укажите время окончания работы", "warn")
            return
        saved = self.app.db.load_day(self.app.current)
        if saved.approved_at or self.app.db.week_received(self.app.current):
            toast("Эта запись уже закрыта", "warn")
            return
        e.approved_at = saved.approved_at
        e.version = self.app.db.increment_day_version(self.app.current)
        can_send = self.app._sync_ready()
        e.sync_status = "pending" if can_send else "local"
        self.app.db.save_day(e)
        if can_send:
            self.app.db.queue_day(e, self.app.db.get("employee_id", ""))
            self.app.flush_outbox()
        toast("Сохранено: %s%s" % (fmt_money(e.total_pay),
                                   " — отправляю на сервер" if can_send else " (локально)"))

    def _send_day_updated(self, e):
        """Совместимость: день уже сохранён, здесь только постановка в очередь."""
        if not self.app._sync_ready():
            return
        self.app.db.queue_day(e, self.app.db.get("employee_id", ""))
        self.app.flush_outbox()

    def clear(self):
        if not getattr(self, "_load_ok", True):
            toast("Экран дня загружен с ошибкой: удаление заблокировано", "warn")
            return
        saved = self.app.db.load_day(self.app.current)
        if saved.approved_at or self.app.db.week_received(self.app.current):
            toast("Эта запись уже закрыта", "warn")
            return
        self.app.db.delete_day(self.app.current)
        self.load(self.app.current)
        toast("Запись удалена", "warn")


# ---------------------------------------------------------------- экран НЕДЕЛЯ
class WeekScreen(Screen):
    def __init__(self, app, **kw):
        super().__init__(name="week", **kw)
        self.app = app
        self._field_editor = None
        # Состояние даты получения (вместо TextInput)
        self._received_date_text = ""

        root = BoxLayout(orientation="vertical")
        self.add_widget(root)

        nav = BoxLayout(size_hint_y=None, height=dp(54), padding=[dp(8), dp(5)],
                        spacing=dp(6))
        with nav.canvas.before:
            Color(*C["surface"])
            nr = Rectangle()
        nav.bind(pos=lambda *a: setattr(nr, "pos", nav.pos),
                 size=lambda *a: setattr(nr, "size", nav.size))
        nav.add_widget(FlatButton("<", bg=C["accent_dark"], height=44, size=18,
                                  size_hint_x=None, width=dp(50),
                                  on_release=lambda *_: self.shift(-1)))
        self.l_title = TLabel("", size=15, font=FONTB, color=C["accent_dark"],
                              halign="center", height=dp(44))
        nav.add_widget(self.l_title)
        nav.add_widget(FlatButton(">", bg=C["accent_dark"], height=44, size=18,
                                  size_hint_x=None, width=dp(50),
                                  on_release=lambda *_: self.shift(1)))
        root.add_widget(nav)

        sc = ScrollView(do_scroll_x=False)
        self.body = BoxLayout(orientation="vertical", size_hint_y=None,
                              padding=[dp(10), dp(10)], spacing=dp(8))
        self.body.bind(minimum_height=self.body.setter("height"))
        sc.add_widget(self.body)
        root.add_widget(sc)

    def shift(self, n):
        self.app.current += dt.timedelta(weeks=n)
        self.refresh()

    def refresh(self):
        self.body.clear_widgets()
        d = self.app.current
        self.l_title.text = week_title(d)
        days = self.app.db.week_days(d)
        today = dt.date.today()
        for e in days:
            dd = e.date_obj
            bg = C["accent_light"] if dd == today else (
                C["surface_alt"] if dd.weekday() >= 5 else C["surface"])
            card = Card(bg=bg, radius=12, padding=[dp(12), dp(10)], spacing=dp(3))
            head = BoxLayout(size_hint_y=None, height=dp(24))
            head.add_widget(TLabel("%s, %02d.%02d" % (WEEKDAYS_RU[dd.weekday()],
                                                      dd.day, dd.month),
                                   size=15, font=FONTB, height=dp(24)))
            head.add_widget(TLabel(fmt_money(e.total_pay) if not e.is_empty else "—",
                                   size=15, font=FONTB, halign="right",
                                   color=C["ok"] if not e.is_empty else C["text_muted"],
                                   height=dp(24)))
            card.add_widget(head)
            if not e.is_empty:
                status = "✓ Одобрено" if e.approved_at else "Ожидает одобрения"
                status_color = C["ok"] if e.approved_at else C["warn"]
                card.add_widget(TLabel(status, size=13, font=FONTB, color=status_color, height=dp(22)))
                s = "%s — %s" % (fmt_time(e.start), fmt_time(e.end)) \
                    if e.start is not None and e.end is not None else ""
                if e.lunch_on and e.lunch_min:
                    s += "  (обед %d мин)" % e.lunch_min
                s += "   ⟶  %s" % fmt_hm_short(e.work_min)
                card.add_widget(TLabel(s, size=13, color=C["text_muted"]))
                if e.extra_min or e.extra_pay:
                    card.add_widget(TLabel(
                        "доп.: %s  •  %s" % (fmt_hm_short(e.extra_min),
                                             fmt_money(e.extra_pay)),
                        size=13, color=C["warn"]))
                if e.penalty:
                    card.add_widget(TLabel("штраф: -%s" % fmt_money(e.penalty), size=13, color=C["danger"]))
                if e.bonus:
                    card.add_widget(TLabel("премия: %s" % fmt_money(e.bonus),
                                           size=13, color=C["accent_dark"]))
                if e.works:
                    card.add_widget(TLabel(e.works, size=13))
            btn = FlatButton("просмотр" if e.approved_at else "открыть", bg=C["surface_alt"], fg=C["accent_dark"],
                             height=34, size=12, font=FONT,
                             on_release=lambda _b, x=dd: self.app.open_day(x))
            card.add_widget(btn)
            self.body.add_widget(card)

        t = Totals(days)
        tot = Card("Итого за неделю", bg=hexc("#C9DFF2"))
        tot.add_widget(Row("Отработано дней", str(t.worked_days)))
        tot.add_widget(Row("Основных часов", fmt_hm(t.work_min)))
        tot.add_widget(Row("Дополнительных", fmt_hm(t.extra_min)))
        tot.add_widget(Row("Оплата за дни", fmt_money(t.day_pay)))
        tot.add_widget(Row("Доп. работы", fmt_money(t.extra_pay)))
        tot.add_widget(Row("Премия", fmt_money(t.bonus)))
        tot.add_widget(Row("Штрафы", "-" + fmt_money(t.penalty) if t.penalty else fmt_money(0)))
        r = Row("К ВЫПЛАТЕ", fmt_money(t.total_pay), bold=True, size=20, color=C["ok"])
        r.height = dp(36)
        tot.add_widget(r)
        self.body.add_widget(tot)
        self.body.add_widget(FlatButton("Поделиться отчётом за неделю",
                                        on_release=lambda *_: self.app.share_week()))

        # === Блок «Сумма получена» — нативный ввод даты ===
        self.payment_box = Card("Сумма получена", bg=C["surface_alt"], radius=10)
        self.payment_status = TLabel("", size=13, color=C["text_muted"])
        self.payment_box.add_widget(self.payment_status)

        # Превью + кнопка вместо TextInput
        self.lbl_received = FlatButton("дд.мм.гггг", height=48,
                                       bg=C["white"], fg=C["text_muted"], size=16,
                                       font=FONT, halign="center",
                                       on_release=lambda *_: self._open_received_editor())
        self.payment_box.add_widget(self.lbl_received)

        self.received_toggle = Toggle("Получил", self._received_toggle)
        self.payment_box.add_widget(self.received_toggle)

        complete = self.app.db.week_complete(d)
        closed = self.app.db.week_received(d)
        if closed:
            self._resend_received(d)
        self.payment_status.text = ("✓ Неделя закрыта окончательно" if closed else
                                    "Все заполненные дни одобрены" if complete else
                                    "Дата станет доступна после одобрения всех заполненных дней")

        received_on = self.app.db.received_on(d) if complete else ""
        if len(received_on) == 10 and received_on[4] == "-" and received_on[7] == "-":
            received_on = received_on[8:10] + "." + received_on[5:7] + "." + received_on[0:4]
        self._received_date_text = received_on
        self._update_received_label()

        locked = not complete or closed
        self.lbl_received.disabled = locked
        self.received_toggle.disabled = locked or not received_on.strip()
        self.received_toggle.set(closed)

        self.body.add_widget(self.payment_box)
        self.body.add_widget(TLabel("", height=dp(8)))

    def _update_received_label(self):
        """Обновляет превью даты получения."""
        if self._received_date_text.strip():
            self.lbl_received.text = self._received_date_text
            self.lbl_received.color = C["text"]
        else:
            self.lbl_received.text = "дд.мм.гггг"
            self.lbl_received.color = C["text_muted"]

    def _open_received_editor(self, *_):
        """Открывает нативный редактор для даты получения."""
        if self.lbl_received.disabled:
            return
        # Снимаем фокус со всех Kivy TextInput перед открытием
        root = getattr(self.app, "root", None)
        if root:
            for w in root.walk():
                if isinstance(w, TextInput) and w.focus:
                    w.focus = False

        title = "Дата получения"
        current = self._received_date_text  # TextWatcher сам нормализует

        if not os.environ.get("ANDROID_ARGUMENT"):
            # Десктоп: простой Popup
            content = BoxLayout(orientation="vertical", spacing=dp(8), padding=[dp(10)] * 2)
            inp = TextInput(text=current, hint_text="ддммгггг", multiline=False,
                            size_hint_y=None, height=dp(56), input_filter="int",
                            background_normal="", background_active="",
                            background_color=C["white"], foreground_color=C["text"],
                            font_name=FONT, font_size=sp(17), padding=[dp(10), dp(12)])
            content.add_widget(inp)
            row = BoxLayout(size_hint_y=None, height=dp(48), spacing=dp(8))
            popup = Popup(title=title, content=content, size_hint=(.9, None), height=dp(200))
            def save(*_):
                self._accept_received_date(inp.text)
                popup.dismiss()
            row.add_widget(FlatButton("Сохранить", height=44, on_release=save))
            row.add_widget(FlatButton("Отмена", bg=C["surface_alt"], fg=C["text"],
                                      height=44, on_release=lambda *_: popup.dismiss()))
            content.add_widget(row)
            popup.open()
            return

        try:
            from field_editor import FieldEditor
            if self._field_editor is None:
                self._field_editor = FieldEditor()

            def completed(status, value):
                Clock.schedule_once(lambda *_: _restart_soft_keyboard(), 0.2)
                if status == "ok":
                    self._accept_received_date(value)

            self._field_editor.open(title, current, "number", completed)
        except Exception as ex:
            toast("Не удалось открыть редактор: %s" % ex, "warn")

    def _accept_received_date(self, raw):
        """Принимает цифры или форматированную дату, сохраняет в состояние."""
        digits = "".join(ch for ch in raw if ch.isdigit())[:8]
        self._received_date_text = _format_date_digits(digits)
        self._update_received_label()
        self._received_date_changed()

    def _resend_received(self, d):
        """Неделя закрыта локально, но сервер мог не узнать (старая сборка)."""
        if not (SYNC_AVAILABLE and self.app.sync_client):
            return
        monday = week_start(d).isoformat()
        sent = getattr(self, "_sent_received_weeks", None)
        if sent is None:
            sent = set()
            self._sent_received_weeks = sent
        if monday in sent:
            return
        emp_id = self.app.db.get("employee_id", "")
        emp_token = (self.app.db.get("employee_token", "")
                     or self.app.db.get("secret_key", ""))
        if not (emp_id and emp_token):
            return
        sent.add(monday)
        version = self.app.db.get_week_version(d)
        pay_date = self.app.db.received_on(d) or dt.date.today().isoformat()
        self.app.sync_client.send_async(
            "payment_received", emp_id, emp_token, monday, pay_date, version)

    def _received_date_changed(self):
        if hasattr(self, "received_toggle"):
            closed = self.app.db.week_received(self.app.current)
            self.received_toggle.disabled = (not self.app.db.week_complete(self.app.current)
                                             or closed or not self._received_date_text.strip())

    def _received_toggle(self, active):
        if not active:
            return
        if not self.app.db.week_complete(self.app.current):
            self.received_toggle.set(False)
            toast("Сначала начальник должен одобрить все заполненные дни", "warn")
            return
        got = _parse_date_ru(self._received_date_text)
        if got is None:
            self.received_toggle.set(False)
            toast("Введите дату в формате ДД.ММ.ГГГГ", "warn")
            return
        version = self.app.db.increment_week_version(self.app.current)
        self.app.db.set_received(self.app.current, got.isoformat())
        self.refresh()
        toast("Неделя окончательно закрыта", "ok")
        if SYNC_AVAILABLE and self.app.sync_client:
            emp_id = self.app.db.get("employee_id", "")
            emp_token = self.app.db.get("employee_token", "") or self.app.db.get("secret_key", "")
            if emp_id and emp_token:
                monday = week_start(self.app.current).isoformat()
                self.app.sync_client.send_async(
                    "payment_received", emp_id, emp_token, monday,
                    got.isoformat(), version)


# --------------------------------------------------------------- экран ИСТОРИЯ
class HistoryScreen(Screen):
    def __init__(self, app, **kw):
        super().__init__(name="hist", **kw)
        self.app = app
        self.anchor = dt.date.today().replace(day=1)
        root = BoxLayout(orientation="vertical")
        self.add_widget(root)

        nav = BoxLayout(size_hint_y=None, height=dp(54), padding=[dp(8), dp(5)],
                        spacing=dp(6))
        with nav.canvas.before:
            Color(*C["surface"])
            nr = Rectangle()
        nav.bind(pos=lambda *a: setattr(nr, "pos", nav.pos),
                 size=lambda *a: setattr(nr, "size", nav.size))
        nav.add_widget(FlatButton("<", bg=C["accent_dark"], height=44, size=18,
                                  size_hint_x=None, width=dp(50),
                                  on_release=lambda *_: self.shift(-1)))
        self.l_title = TLabel("", size=16, font=FONTB, color=C["accent_dark"],
                              halign="center", height=dp(44))
        nav.add_widget(self.l_title)
        nav.add_widget(FlatButton(">", bg=C["accent_dark"], height=44, size=18,
                                  size_hint_x=None, width=dp(50),
                                  on_release=lambda *_: self.shift(1)))
        root.add_widget(nav)

        sc = ScrollView(do_scroll_x=False)
        self.body = BoxLayout(orientation="vertical", size_hint_y=None,
                              padding=[dp(10), dp(10)], spacing=dp(6))
        self.body.bind(minimum_height=self.body.setter("height"))
        sc.add_widget(self.body)
        root.add_widget(sc)

    def shift(self, n):
        m = self.anchor.month - 1 + n
        y = self.anchor.year + m // 12
        self.anchor = dt.date(y, m % 12 + 1, 1)
        self.refresh()

    def refresh(self):
        self.body.clear_widgets()
        self.l_title.text = month_title(self.anchor)
        days = self.app.db.month_days(self.anchor)
        wk = []
        for e in days:
            dd = e.date_obj
            if not e.is_empty:
                card = Card(radius=10, padding=[dp(12), dp(8)], spacing=dp(2))
                h = BoxLayout(size_hint_y=None, height=dp(22))
                h.add_widget(TLabel("%02d.%02d %s" % (dd.day, dd.month,
                                                      WEEKDAYS_RU_SHORT[dd.weekday()]),
                                    size=14, font=FONTB, height=dp(22)))
                h.add_widget(TLabel("%s  •  %s" % (fmt_hm_short(e.total_min),
                                                   fmt_money(e.total_pay)),
                                    size=14, font=FONTB, halign="right",
                                    color=C["ok"], height=dp(22)))
                card.add_widget(h)
                if e.works:
                    card.add_widget(TLabel(e.works, size=12, color=C["text_muted"]))
                card.add_widget(FlatButton("открыть", bg=C["surface_alt"],
                                           fg=C["accent_dark"], height=30, size=11,
                                           font=FONT,
                                           on_release=lambda _b, x=dd: self.app.open_day(x)))
                self.body.add_widget(card)
            wk.append(e)
            if dd.weekday() == 6 or dd == days[-1].date_obj:
                t = Totals(wk)
                if t.worked_days:
                    c = Card(bg=hexc("#E3EDF7"), radius=8, padding=[dp(12), dp(6)])
                    c.add_widget(Row("неделя: %d дн., %s" % (t.worked_days,
                                                             fmt_hm_short(t.total_min)),
                                     fmt_money(t.total_pay), bold=True, size=13,
                                     color=C["accent_dark"]))
                    self.body.add_widget(c)
                wk = []
        mt = Totals(days)
        tot = Card("Итого за %s" % month_title(self.anchor), bg=hexc("#C9DFF2"))
        tot.add_widget(Row("Отработано дней", str(mt.worked_days)))
        tot.add_widget(Row("Часов основных", fmt_hm(mt.work_min)))
        tot.add_widget(Row("Часов дополнительных", fmt_hm(mt.extra_min)))
        tot.add_widget(Row("Оплата за дни", fmt_money(mt.day_pay)))
        tot.add_widget(Row("Доп. работы", fmt_money(mt.extra_pay)))
        tot.add_widget(Row("Премии", fmt_money(mt.bonus)))
        r = Row("ВСЕГО", fmt_money(mt.total_pay), bold=True, size=20, color=C["ok"])
        r.height = dp(36)
        tot.add_widget(r)
        self.body.add_widget(tot)
        self.body.add_widget(FlatButton("Поделиться отчётом за месяц",
                                        on_release=lambda *_: self.app.share_month(self.anchor)))
        self.body.add_widget(TLabel("", height=dp(8)))


# ------------------------------------------------------------- экран НАСТРОЙКИ
class SettingsScreen(Screen):
    def __init__(self, app, **kw):
        super().__init__(name="set", **kw)
        self.app = app
        self._field_editor = None
        # Состояния полей, которые теперь вводятся через нативный диалог
        self._restore_name_text = ""
        self._restore_birth_text = ""
        self._employee_text = ""
        self._organization_text = ""
        self._secret_key_text = ""
        sc = ScrollView(do_scroll_x=False)
        self.add_widget(sc)
        body = BoxLayout(orientation="vertical", size_hint_y=None,
                         padding=[dp(10), dp(12)], spacing=dp(10))
        body.bind(minimum_height=body.setter("height"))
        sc.add_widget(body)
        c1 = Card("Оплата")
        self.f_rate = field("Ставка за час основной работы, ₽", "250", True)
        self.f_xrate = field("Ставка за час доп. работ, ₽", "250", True)
        c1.add_widget(self.f_rate)
        c1.add_widget(self.f_xrate)
        body.add_widget(c1)
        c2 = Card("По умолчанию для нового дня")
        self.f_ds = field("Начало работы", "8:00")
        self.f_de = field("Конец работы", "17:00")
        self.f_dl = field("Обед, минут", "60", True)
        for f in (self.f_ds, self.f_de, self.f_dl):
            c2.add_widget(f)
        body.add_widget(c2)
        c3 = Card("Данные для отчётов")
        c3.add_widget(TLabel("Ф. И. О. работника",
                             size=12, color=C["text_muted"], height=dp(18)))
        self.lbl_emp = FlatButton("Введите ФИО", height=48,
                                  bg=C["white"], fg=C["text_muted"], size=16,
                                  font=FONT, halign="center",
                                  on_release=lambda *_: self._open_field_editor("employee"))
        c3.add_widget(self.lbl_emp)
        c3.add_widget(TLabel("Организация / участок",
                             size=12, color=C["text_muted"], height=dp(18)))
        self.lbl_org = FlatButton("Введите организацию", height=48,
                                  bg=C["white"], fg=C["text_muted"], size=16,
                                  font=FONT, halign="center",
                                  on_release=lambda *_: self._open_field_editor("organization"))
        c3.add_widget(self.lbl_org)
        body.add_widget(c3)
        c_sync = Card("Синхронизация с Windows", bg=hexc("#E3EDF7"))
        c_sync.add_widget(TLabel("Секретный ключ сотрудника (employee_token)",
                                 size=12, color=C["text_muted"], height=dp(18)))
        self.lbl_key = FlatButton("Введите секретный ключ", height=48,
                                  bg=C["white"], fg=C["text_muted"], size=16,
                                  font=FONT, halign="center",
                                  on_release=lambda *_: self._open_field_editor("secret"))
        c_sync.add_widget(self.lbl_key)
        self.f_emp_id = field("employee_id (заполнится автоматически)", "")
        self.f_emp_id.input.disabled = True
        c_sync.add_widget(self.f_emp_id)
        # === ФИО и Дата рождения — нативный ввод вместо Kivy TextInput ===
        # ФИО
        c_sync.add_widget(TLabel("ФИО (для восстановления аккаунта)",
                                 size=12, color=C["text_muted"], height=dp(18)))
        self.lbl_restore_name = FlatButton("Введите ФИО", height=48,
                                           bg=C["white"], fg=C["text_muted"], size=16,
                                           font=FONT, halign="center",
                                           on_release=lambda *_: self._open_field_editor("name"))
        c_sync.add_widget(self.lbl_restore_name)
        # Дата рождения
        c_sync.add_widget(TLabel("Дата рождения (ДД.ММ.ГГГГ)",
                                 size=12, color=C["text_muted"], height=dp(18)))
        self.lbl_restore_birth = FlatButton("дд.мм.гггг", height=48,
                                            bg=C["white"], fg=C["text_muted"], size=16,
                                            font=FONT, halign="center",
                                            on_release=lambda *_: self._open_field_editor("birth"))
        c_sync.add_widget(self.lbl_restore_birth)
        self.lbl_sync = TLabel("", size=12, color=C["text_muted"])
        c_sync.add_widget(self.lbl_sync)
        sync_btns = BoxLayout(size_hint_y=None, height=dp(50), spacing=dp(8))
        self.btn_bind = FlatButton("ПРИВЯЗАТЬ", bg=C["accent_light"],
                                   fg=C["accent_dark"], height=50, size=13,
                                   on_release=lambda _b: self.bind_device())
        self.btn_restore = FlatButton("ВОССТАНОВИТЬ АККАУНТ", bg=C["warn"],
                                      height=50, size=13,
                                      on_release=lambda _b: self.restore_account())
        sync_btns.add_widget(self.btn_bind)
        sync_btns.add_widget(self.btn_restore)
        c_sync.add_widget(sync_btns)
        body.add_widget(c_sync)
        body.add_widget(FlatButton("СОХРАНИТЬ НАСТРОЙКИ", height=54,
                                   on_release=lambda *_: self.save()))
        c4 = Card("Данные")
        c4.add_widget(TLabel("База: " + self.app.db.path, size=11,
                             color=C["text_muted"]))
        c4.add_widget(FlatButton("Создать резервную копию", bg=C["surface_alt"],
                                 fg=C["text"], font=FONT, height=46,
                                 on_release=lambda *_: self.backup()))
        self.btn_restore_backup = FlatButton("Восстановить из резервной копии", bg=C["surface_alt"],
                                             fg=C["text"], font=FONT, height=52, size=13,
                                             on_release=lambda *_: self.app.restore_controller.open())
        c4.add_widget(self.btn_restore_backup)
        body.add_widget(c4)
        body.add_widget(TLabel("Табель 2.0  •  учёт рабочего времени и выплат\nверсия 2.0.0",
                               size=12, color=C["text_muted"], halign="center"))
        body.add_widget(TLabel("С серверной синхронизацией", size=12,
                               color=C["accent_dark"], halign="center"))
        self.load()

    # --- Нативный ввод для полей настроек ---
    def _open_field_editor(self, which, *_):
        """Открывает нативный Android EditText для поля настроек."""
        # Снимаем фокус со всех Kivy TextInput
        root = getattr(self.app, "root", None)
        if root:
            for w in root.walk():
                if isinstance(w, TextInput) and w.focus:
                    w.focus = False
        if which == "name":
            title = "ФИО (для восстановления аккаунта)"
            current = self._restore_name_text
            kind = "text"
        elif which == "birth":
            title = "Дата рождения (ДД.ММ.ГГГГ)"
            current = self._restore_birth_text  # TextWatcher сам нормализует
            kind = "number"
        elif which == "employee":
            title = "Ф. И. О. работника"
            current = self._employee_text
            kind = "text"
        elif which == "organization":
            title = "Организация / участок"
            current = self._organization_text
            kind = "text"
        elif which == "secret":
            title = "Секретный ключ сотрудника"
            current = self._secret_key_text
            kind = "secret"
        else:
            return
        if not os.environ.get("ANDROID_ARGUMENT"):
            # Десктоп: Popup
            content = BoxLayout(orientation="vertical", spacing=dp(8), padding=[dp(10)] * 2)
            inp = TextInput(text=current, hint_text=title, multiline=False,
                            size_hint_y=None, height=dp(56),
                            background_normal="", background_active="",
                            background_color=C["white"], foreground_color=C["text"],
                            font_name=FONT, font_size=sp(17), padding=[dp(10), dp(12)])
            content.add_widget(inp)
            row = BoxLayout(size_hint_y=None, height=dp(48), spacing=dp(8))
            popup = Popup(title=title, content=content, size_hint=(.9, None), height=dp(200))
            def save(*_):
                self._accept_field(which, inp.text)
                popup.dismiss()
            row.add_widget(FlatButton("Сохранить", height=44, on_release=save))
            row.add_widget(FlatButton("Отмена", bg=C["surface_alt"], fg=C["text"],
                                      height=44, on_release=lambda *_: popup.dismiss()))
            content.add_widget(row)
            popup.open()
            return
        try:
            from field_editor import FieldEditor
            if self._field_editor is None:
                self._field_editor = FieldEditor()
            def completed(status, value):
                Clock.schedule_once(lambda *_: _restart_soft_keyboard(), 0.2)
                if status == "ok":
                    self._accept_field(which, value)
            self._field_editor.open(title, current, kind, completed)
        except Exception as ex:
            toast("Не удалось открыть редактор: %s" % ex, "warn")

    def _accept_field(self, which, value):
        """Сохраняет результат нативного ввода в состояние и обновляет превью."""
        if which == "name":
            self._restore_name_text = value.strip()
            self._update_restore_labels()
        elif which == "birth":
            digits = "".join(ch for ch in value if ch.isdigit())[:8]
            self._restore_birth_text = _format_date_digits(digits)
            self._update_restore_labels()
        elif which == "employee":
            self._employee_text = value.strip()
            self._update_field_labels()
        elif which == "organization":
            self._organization_text = value.strip()
            self._update_field_labels()
        elif which == "secret":
            self._secret_key_text = value.strip()
            self._update_field_labels()

    def _update_restore_labels(self):
        """Обновляет текст кнопок-превью."""
        if self._restore_name_text:
            self.lbl_restore_name.text = self._restore_name_text
            self.lbl_restore_name.color = C["text"]
        else:
            self.lbl_restore_name.text = "Введите ФИО"
            self.lbl_restore_name.color = C["text_muted"]
        if self._restore_birth_text:
            self.lbl_restore_birth.text = self._restore_birth_text
            self.lbl_restore_birth.color = C["text"]
        else:
            self.lbl_restore_birth.text = "дд.мм.гггг"
            self.lbl_restore_birth.color = C["text_muted"]

    def _update_field_labels(self):
        """Обновляет превью для ФИО, Организации и Секретного ключа."""
        if self._employee_text:
            self.lbl_emp.text = self._employee_text
            self.lbl_emp.color = C["text"]
        else:
            self.lbl_emp.text = "Введите ФИО"
            self.lbl_emp.color = C["text_muted"]
        if self._organization_text:
            self.lbl_org.text = self._organization_text
            self.lbl_org.color = C["text"]
        else:
            self.lbl_org.text = "Введите организацию"
            self.lbl_org.color = C["text_muted"]
        if self._secret_key_text:
            # В превью ключ скрыт звёздочками; полностью виден только в диалоге
            self.lbl_key.text = "•" * min(len(self._secret_key_text), 24)
            self.lbl_key.color = C["text"]
        else:
            self.lbl_key.text = "Введите секретный ключ"
            self.lbl_key.color = C["text_muted"]

    def load(self):
        db = self.app.db
        self.f_rate.input.text = db.get("rate", "250")
        self.f_xrate.input.text = db.get("extra_rate", "250")
        self.f_ds.input.text = db.get("default_start", "8:00")
        self.f_de.input.text = db.get("default_end", "17:00")
        self.f_dl.input.text = db.get("default_lunch", "60")
        self._employee_text = db.get("employee", "")
        self._organization_text = db.get("organization", "")
        self._secret_key_text = db.get("employee_token", "") or db.get("secret_key", "")
        self._update_field_labels()
        self.f_emp_id.input.text = db.get("employee_id", "")
        emp_id = db.get("employee_id", "")
        if SYNC_AVAILABLE and self.app.sync_client:
            status = "привязано" if emp_id else "не привязано"
            self.lbl_sync.text = ("ID устройства: %s…\nСтатус: %s"
                                  % (self.app.sync_client.device_id[:8], status))
        else:
            self.lbl_sync.text = "Синхронизация недоступна в этой сборке"

    def save(self):
        db = self.app.db
        db.set("rate", _f(self.f_rate.input.text, 250))
        db.set("extra_rate", _f(self.f_xrate.input.text, 250))
        db.set("default_start", self.f_ds.input.text or "8:00")
        db.set("default_end", self.f_de.input.text or "17:00")
        db.set("default_lunch", self.f_dl.input.text or "60")
        db.set("employee", self._employee_text)
        db.set("organization", self._organization_text)
        db.set("secret_key", self._secret_key_text)
        db.set("employee_token", self._secret_key_text)
        db.set("employee_id", self.f_emp_id.input.text)
        toast("Настройки сохранены")

    def bind_device(self):
        """Сценарий 2: привязка нового Android к существующему аккаунту Windows."""
        if not (SYNC_AVAILABLE and self.app.sync_client):
            toast("Синхронизация недоступна", "warn")
            return
        token = self._secret_key_text.strip()
        if not token:
            toast("Введите секретный ключ сотрудника", "warn")
            return
        self.btn_bind.disabled = True
        self.btn_restore.disabled = True
        self.lbl_sync.text = "Привязка устройства…"
        def callback(result):
            def apply():
                self.btn_bind.disabled = False
                self.btn_restore.disabled = False
                if result.get("ok") and result.get("status") in ("linked", "already_linked"):
                    emp_id = result.get("employee_id", "")
                    emp_token = result.get("employee_token", token)
                    self.app.db.set("employee_id", emp_id)
                    self.app.db.set("employee_token", emp_token)
                    self.app.db.set("secret_key", emp_token)
                    self.app.sync_client.set_credentials(emp_id, emp_token)
                    Clock.schedule_once(lambda *_: self.app._poll_sync(0), 1.5)
                    self.load()
                    toast("✓ Устройство привязано", "ok")
                else:
                    self.lbl_sync.text = "Ошибка: %s" % result.get("error", "неизвестно")
                    toast("Привязка не удалась", "warn")
            Clock.schedule_once(lambda *_: apply(), 0)
        self.app.sync_client.send_async("bind_device", token, callback=callback)

    def restore_account(self):
        """Сценарий 3: восстановление полной истории на новом устройстве."""
        if not (SYNC_AVAILABLE and self.app.sync_client):
            toast("Синхронизация недоступна", "warn")
            return
        # Читаем из переменных состояния (нативный ввод), а не из TextInput
        name = self._restore_name_text.strip()
        birth_raw = self._restore_birth_text.strip()
        if not name or not birth_raw:
            toast("Введите ФИО и дату рождения", "warn")
            return
        birth_date = _parse_date_ru(birth_raw)
        if birth_date is None:
            toast("Введите дату в формате ДД.ММ.ГГГГ", "warn")
            return
        birth_iso = birth_date.isoformat()
        self.btn_bind.disabled = True
        self.btn_restore.disabled = True
        self.lbl_sync.text = "Восстановление аккаунта…"
        def callback(result):
            def apply():
                self.btn_bind.disabled = False
                self.btn_restore.disabled = False
                if not (result.get("ok") and result.get("status") == "restored"):
                    self.lbl_sync.text = "Ошибка: %s" % result.get("error", "неизвестно")
                    toast("Восстановление не удалось: %s" % result.get("error", ""), "warn")
                    return
                self._import_server_state(result)
            Clock.schedule_once(lambda *_: apply(), 0)
        self.app.sync_client.send_async("restore_account", name, birth_iso, callback=callback)

    def _import_server_state(self, result):
        """Импортирует timesheet_state и payment_state в локальную БД."""
        emp_id = result.get("employee_id", "")
        emp_token = result.get("employee_token", "")
        self.app.db.set("employee_id", emp_id)
        self.app.db.set("employee_token", emp_token)
        self.app.db.set("secret_key", emp_token)
        self.app.sync_client.set_credentials(emp_id, emp_token)
        Clock.schedule_once(lambda *_: self.app._poll_sync(0), 1.5)
        days_imported = 0
        for item in result.get("timesheet_state", []):
            date = item.get("date", "")
            version = int(item.get("version", 1) or 1)
            payload = item.get("payload", {}) or {}
            entry_data = payload.get("entry", {}) or {}
            if not date or not entry_data:
                continue
            existing = self.app.db.load_day(date)
            if existing and getattr(existing, "version", 1) >= version:
                continue
            try:
                entry_data["date"] = date
                entry_data["version"] = version
                entry_data["sync_status"] = "synced"
                entry_data.setdefault("lunch_on", False)
                entry_data.setdefault("extra_on", False)
                entry_data.setdefault("extra_use_fixed", False)
                entry_data.setdefault("penalty_on", False)
                e = DayEntry(**entry_data)
                self.app.db.save_day(e)
                approved_at = payload.get("approved_at", "")
                if approved_at:
                    self.app.db.mark_approved(date, approved_at)
                days_imported += 1
            except Exception:
                continue
        weeks_imported = 0
        for item in result.get("payment_state", []):
            week_id = item.get("week_id", "")
            payment_date = item.get("payment_date", "")
            payment_confirmed = bool(item.get("payment_confirmed"))
            if not week_id or not payment_confirmed or not payment_date:
                continue
            try:
                monday = dt.date.fromisoformat(week_id)
                if not self.app.db.week_received(monday):
                    self.app.db.set_received(monday, payment_date)
                    weeks_imported += 1
            except Exception:
                continue
        self.load()
        try:
            self.app.s_day.load(self.app.current)
            self.app.s_week.refresh()
            self.app.s_hist.refresh()
        except Exception:
            pass
        self.lbl_sync.text = ("Импортировано: %d дней, %d закрытых недель"
                              % (days_imported, weeks_imported))
        toast("Аккаунт восстановлен: %d дней" % days_imported, "ok")

    def backup(self):
        """Save JSON through Android's system document picker."""
        p = os.path.join(
            self.app.data_dir,
            "tabel_backup_%s.json" % dt.datetime.now().strftime("%Y%m%d_%H%M%S_%f"),
        )
        if getattr(self.app, '_restoring', False) or self.app._backup_pending_path:
            return
        try:
            self.app.db.export_json(p)
        except Exception as ex:
            self.app._popup('Ошибка резервной копии', str(ex))
            return
        if android_activity is None or not os.environ.get("ANDROID_ARGUMENT"):
            toast("Копия создана: " + p, "ok")
            return
        try:
            self.app.begin_backup_save(p)
        except Exception as ex:
            toast("Не удалось открыть окно сохранения: %s" % ex, "warn")


# ---------------------------------------------------------------- приложение
class TabelApp(App):
    title = "Табель 2.0"

    def build(self):
        self.data_dir = self.user_data_dir
        os.makedirs(self.data_dir, exist_ok=True)
        self.db = Storage(os.path.join(self.data_dir, "timecard.db"))
        self.current = dt.date.today()
        self._backup_pending_path = None
        self._backup_result_bound = False
        self._restoring = False

        from restore_ui import RestoreController
        self.restore_controller = RestoreController(self)

        # === ИНИЦИАЛИЗАЦИЯ СИНХРОНИЗАЦИИ ===
        self.sync_client = None
        self.sync_event = None
        if SYNC_AVAILABLE:
            device_id_file = os.path.join(self.data_dir, "device_id.txt")
            self.sync_client = SyncClient(SYNC_API_URL, SYNC_API_TOKEN, device_id_file)
            emp_id = self.db.get("employee_id", "")
            emp_token = self.db.get("employee_token", "") or self.db.get("secret_key", "")
            if emp_id and emp_token:
                self.sync_client.set_credentials(emp_id, emp_token)
            self.sync_event = Clock.schedule_interval(self._poll_sync, 30)
            Clock.schedule_once(lambda *_: self._poll_sync(0), 3)
            self._outbox_busy = False
            Clock.schedule_interval(self._flush_outbox_tick, 60)
            Clock.schedule_once(lambda *_: self.flush_outbox(), 5)

        Window.clearcolor = C["bg"]
        Window.softinput_mode = "resize"

        root = BoxLayout(orientation="vertical")
        # шапка
        head = BoxLayout(orientation="vertical", size_hint_y=None, height=dp(64),
                         padding=[dp(16), dp(8)])
        with head.canvas.before:
            Color(*C["accent"])
            hr = Rectangle()
        head.bind(pos=lambda *a: setattr(hr, "pos", head.pos),
                  size=lambda *a: setattr(hr, "size", head.size))
        head.add_widget(TLabel("ТАБЕЛЬ 2.0", size=20, font=FONTB, color=C["white"],
                               height=dp(28)))
        today = dt.date.today()
        head.add_widget(TLabel("%s, %d %s %d" % (WEEKDAYS_RU[today.weekday()], today.day,
                                                 MONTHS_RU[today.month - 1].lower(),
                                                 today.year),
                               size=12, color=hexc("#DCEBF8"), height=dp(20)))
        root.add_widget(head)

        self.sm = ScreenManager(transition=SlideTransition(duration=0.18))
        self.s_day = DayScreen(self)
        self.s_week = WeekScreen(self)
        self.s_hist = HistoryScreen(self)
        self.s_set = SettingsScreen(self)
        for s in (self.s_day, self.s_week, self.s_hist, self.s_set):
            self.sm.add_widget(s)
        root.add_widget(self.sm)

        # нижняя навигация
        nav = BoxLayout(size_hint_y=None, height=dp(58), spacing=dp(2),
                         padding=[dp(4), dp(4)])
        with nav.canvas.before:
            Color(*C["surface"])
            nr = Rectangle()
            Color(*C["border"])
            nl = Line(width=1)
        nav.bind(pos=lambda *a: (setattr(nr, "pos", nav.pos),
                                 setattr(nl, "points", [nav.x, nav.top,
                                                        nav.right, nav.top])),
                 size=lambda *a: (setattr(nr, "size", nav.size),
                                  setattr(nl, "points", [nav.x, nav.top,
                                                         nav.right, nav.top])))
        self.nav_btns = {}
        for key, label in (("day", "День"), ("week", "Неделя"),
                           ("hist", "История"), ("set", "Настройки")):
            b = FlatButton(label, bg=C["surface"], fg=C["text_muted"], height=50,
                           size=13, font=FONT, radius=8,
                           on_release=lambda _b, k=key: self.go(k))
            self.nav_btns[key] = b
            nav.add_widget(b)
        root.add_widget(nav)

        self.s_day.load(self.current)
        self.go("day")
        return root

    def _sync_ready(self):
        return bool(SYNC_AVAILABLE and self.sync_client and
                    self.db.get("employee_id", "") and
                    (self.db.get("employee_token", "") or self.db.get("secret_key", "")))

    def _flush_outbox_tick(self, _dt):
        self.flush_outbox()

    def on_resume(self):
        """Android: вернулись из фона — сразу досылаем всё, что накопилось.
        Пока приложение свёрнуто, Clock не тикает, поэтому таймер тут не поможет."""
        self.flush_outbox()

    def flush_outbox(self):
        """Досылает накопленные дни. Работа идёт в потоке, UI не блокируется."""
        if not self._sync_ready() or getattr(self, "_outbox_busy", False):
            return
        self._outbox_busy = True
        emp_id = self.db.get("employee_id", "")

        def worker():
            try:
                self.db.backfill_outbox(emp_id)
                self.sync_client.flush_outbox(self.db)
            except Exception:
                pass
            finally:
                self._outbox_busy = False
            Clock.schedule_once(lambda *_: self._refresh_ui(), 0)

        threading.Thread(target=worker, daemon=True).start()

    def _poll_sync(self, _dt):
        """Фоновая синхронизация - получение команд из очереди."""
        if not (SYNC_AVAILABLE and self.sync_client):
            return
        if not (self.db.get("employee_id", "") and
                (self.db.get("employee_token", "") or self.db.get("secret_key", ""))):
            return

        def process(result):
            if not result.get("ok"):
                return
            items = [it for it in result.get("items", [])
                     if it.get("command") == "day_approved"]
            if not items:
                return
            Clock.schedule_once(lambda _dt2: self._apply_approved(items), 0)

        self.sync_client.send_async("poll_commands", callback=process)

    def _apply_approved(self, items):
        """Применяет одобрения ТОЛЬКО в главном потоке: здесь доступен SQLite."""
        changed = []
        for item in items:
            payload = item.get("payload", {}) or {}
            date = payload.get("date", "")
            if not date:
                continue
            try:
                if not self.db.is_approved(date):
                    self.db.mark_approved(date)
                    changed.append(date)
            except Exception as ex:
                from kivy.logger import Logger
                Logger.exception("apply approved failed: %s" % date)
        if changed:
            changed.sort()
            toast("Начальник одобрил: " +
                  ", ".join(d[8:10] + "." + d[5:7] for d in changed), "ok")
            self._refresh_ui()

    def _refresh_ui(self):
        """Обновляет UI после получения команды синхронизации."""
        cur = self.sm.current
        if cur == "day":
            self.s_day.load(self.current)
        elif cur == "week":
            self.s_week.refresh()
        elif cur == "hist":
            self.s_hist.refresh()

    def on_resume(self):
        def _heal(_dt):
            root = getattr(self, "root", None)
            if root is None:
                return
            try:
                for w in root.walk():
                    if isinstance(w, TextInput):
                        w.focus = False
            except Exception:
                pass
            _restart_soft_keyboard()
        Clock.schedule_once(_heal, 0.3)

    def go(self, key):
        if key == "week":
            self.s_week.refresh()
        elif key == "hist":
            self.s_hist.anchor = self.current.replace(day=1)
            self.s_hist.refresh()
        elif key == "set":
            self.s_set.load()
        self.sm.current = key
        for k, b in self.nav_btns.items():
            act = (k == key)
            b._bg = C["accent_light"] if act else C["surface"]
            b._c.rgba = b._bg
            b.color = C["accent_dark"] if act else C["text_muted"]
            b.font_name = FONTB if act else FONT

    def open_day(self, d):
        self.s_day.load(d)
        self.go("day")

    # -- «поделиться» текстовым отчётом --
    def _share(self, text):
        try:
            from jnius import autoclass, cast
            PythonActivity = autoclass("org.kivy.android.PythonActivity")
            Intent = autoclass("android.content.Intent")
            String = autoclass("java.lang.String")
            intent = Intent()
            intent.setAction(Intent.ACTION_SEND)
            intent.setType("text/plain")
            intent.putExtra(Intent.EXTRA_TEXT, cast("java.lang.CharSequence",
                                                    String(text)))
            act = PythonActivity.mActivity
            act.startActivity(Intent.createChooser(intent, cast(
                "java.lang.CharSequence", String("Отправить отчёт"))))
        except Exception:
            p = os.path.join(self.data_dir, "otchet.txt")
            with open(p, "w", encoding="utf-8") as f:
                f.write(text)
            self._popup("Отчёт", text)

    def _popup(self, title, text):
        sc = ScrollView()
        lbl = TLabel(text, size=13)
        lbl.font_name = "Regular"
        sc.add_widget(lbl)
        Popup(title=title, content=sc, size_hint=(0.92, 0.8),
              title_font=FONTB).open()

    def begin_backup_save(self, path):
        if self._backup_pending_path or self._restoring:
            toast("Операция с копией уже выполняется", "warn")
            return
        if android_activity is None:
            return
        self._backup_pending_path = path
        try:
            from android.runnable import run_on_ui_thread
            android_activity.bind(on_activity_result=self._on_backup_result)
            self._backup_result_bound = True

            @run_on_ui_thread
            def launch():
                try:
                    from jnius import autoclass
                    Intent = autoclass("android.content.Intent")
                    intent = Intent(Intent.ACTION_CREATE_DOCUMENT)
                    intent.addCategory(Intent.CATEGORY_OPENABLE)
                    intent.setType("application/json")
                    intent.putExtra(Intent.EXTRA_TITLE, os.path.basename(path))
                    autoclass("org.kivy.android.PythonActivity").mActivity.startActivityForResult(intent, 4817)
                except Exception as ex:
                    Clock.schedule_once(lambda _dt, msg=str(ex): self._backup_done(msg), 0)
            launch()
        except Exception as ex:
            self._backup_done(str(ex))

    def _backup_done(self, error=None, cancelled=False):
        if self._backup_result_bound:
            android_activity.unbind(on_activity_result=self._on_backup_result)
            self._backup_result_bound = False
        self._backup_pending_path = None
        if getattr(self, '_stopping', False):
            return
        if error:
            self._popup("Ошибка сохранения копии", error)
        elif cancelled:
            toast("Сохранение отменено", "warn")
        else:
            toast("Резервная копия сохранена", "ok")

    def _on_backup_result(self, request_code, result_code, intent):
        if request_code != 4817:
            return
        try:
            uri = str(intent.getData().toString()) if result_code == -1 and intent is not None and intent.getData() is not None else None
            Clock.schedule_once(lambda _dt: self._write_backup_uri(uri), 0)
        except Exception as ex:
            Clock.schedule_once(lambda _dt, msg=str(ex): self._backup_done(msg), 0)

    def _write_backup_uri(self, uri):
        path = self._backup_pending_path
        if getattr(self, '_stopping', False) or not path:
            return
        if self._backup_result_bound:
            android_activity.unbind(on_activity_result=self._on_backup_result)
            self._backup_result_bound = False
        if uri is None:
            self._backup_done(cancelled=True)
            return
        import threading
        def copy_file():
            try:
                from jnius import autoclass
                Uri = autoclass("android.net.Uri")
                resolver = autoclass("org.kivy.android.PythonActivity").mActivity.getContentResolver()
                output = resolver.openOutputStream(Uri.parse(uri), "wt")
                if output is None:
                    raise IOError("Не удалось открыть файл")
                try:
                    with open(path, "rb") as source:
                        while True:
                            chunk = source.read(65536)
                            if not chunk:
                                break
                            output.write(bytearray(chunk))
                    output.flush()
                finally:
                    output.close()
                Clock.schedule_once(lambda _dt: self._backup_done(), 0)
            except Exception as ex:
                Clock.schedule_once(lambda _dt, msg=str(ex): self._backup_done(msg), 0)
        threading.Thread(target=copy_file, daemon=True).start()

    def share_week(self):
        days = self.db.week_days(self.current)
        self._share(reports.export_text(days, "Табель 2.0. Неделя " +
                                        week_title(self.current)))

    def share_month(self, anchor):
        days = self.db.month_days(anchor)
        self._share(reports.export_text(days, "Табель 2.0. " + month_title(anchor)))

    def on_pause(self):
        if getattr(self, '_restoring', False):
            return True
        try:
            if not getattr(self.s_day, "_load_ok", True):
                return True
            e = self.s_day.collect()
            saved = self.db.load_day(self.current)
            if not e.is_empty and not saved.approved_at and not self.db.week_received(self.current):
                e.approved_at = saved.approved_at
                e.version = saved.version or 1
                e.sync_status = saved.sync_status
                self.db.save_day(e)
        except Exception:
            pass
        return True

    def on_stop(self):
        if self.sync_event:
            self.sync_event.cancel()
        self._stopping = True
        self.on_pause()
        try:
            self.restore_controller.close()
            if self._backup_result_bound:
                android_activity.unbind(on_activity_result=self._on_backup_result)
                self._backup_result_bound = False
            editor = getattr(self.s_day, '_native_editor', None)
            if editor:
                editor.close()
        finally:
            self.db.close()


def _f(text, default=0.0):
    try:
        return float(str(text).replace(",", ".").replace(" ", ""))
    except (TypeError, ValueError):
        return default


def _num(v):
    v = float(v or 0)
    return str(int(v)) if abs(v - int(v)) < 1e-9 else ("%.2f" % v)


def _parse_date_ru(text):
    """'05.10.2026' / '05/10/2026' / '05-10-2026' / '5.10.2026' / '05.10.26'
    и '05102026' (8 цифр без разделителей) -> date.
    None, если ввод не распознан или дата не существует."""
    s = str(text or "").strip()
    s = s.replace("/", ".").replace("-", ".").replace("  ", " ")
    if not s:
        return None
    if s.isascii() and s.isdigit() and len(s) == 8:
        s = s[:2] + "." + s[2:4] + "." + s[4:]
    parts = s.split(".")
    if len(parts) != 3:
        return None
    if not all(p.isascii() and p.isdigit() for p in parts):
        return None
    d_s, m_s, y_s = parts
    if len(y_s) == 2:
        y_s = ("20" if int(y_s) < 70 else "19") + y_s
    if not (len(d_s) in (1, 2) and len(m_s) in (1, 2) and len(y_s) == 4):
        return None
    try:
        return dt.date(int(y_s), int(m_s), int(d_s))
    except ValueError:
        return None


if __name__ == "__main__":
    TabelApp().run()
