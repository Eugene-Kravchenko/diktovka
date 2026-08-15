#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
Диктовка голосом -> текст, с распознаванием на лету.

Текст появляется прямо во время речи: программа режет поток по паузам
и распознаёт куски, не дожидаясь конца. К моменту, когда нажимаешь
«стоп», почти всё уже расшифровано.

Вкладки: Диктовка · История (с избранным и категориями) · Статистика.
Запуск: ярлык «Диктовка» или python dictate.py
"""

import ctypes
import datetime as dt
import json
import queue
import threading
import tkinter as tk
from collections import deque
from pathlib import Path
from tkinter import ttk

import numpy as np
import sounddevice as sd
from faster_whisper import WhisperModel

# ---------- настройки ----------

# Два прохода. Пока говоришь, куски распознаёт быстрая модель — текст видно
# сразу. Когда останавливаешь, в режиме «Точно» вся запись целиком проходит
# через модель поточнее и заменяет черновик.
#
# Почему так: Whisper считает окно в 30 секунд целиком, поэтому кусок в 4
# секунды стоит почти столько же, сколько в 30. На кусках small отстаёт от
# речи (38 сек счёта на 30 сек речи), base — обгоняет её вдвое.
MODELS = {"fast": "base", "exact": "small"}
LIVE_MODEL = "fast"           # чем распознаём куски на лету
DEFAULT_MODE = "exact"

LANGUAGE = "ru"
SAMPLE_RATE = 16000
TYPING_WPM = 35               # скорость набора руками, для подсчёта экономии
RETENTION_DAYS = 30           # сколько хранить неизбранные записи

# Нарезка потока на куски. Whisper всегда считает окно в 30 секунд, поэтому
# кусок в 3 секунды стоит почти столько же, сколько в 15 — мелко резать
# невыгодно. Режем по паузам, но не мельче CHUNK_MIN_SEC.
CHUNK_MIN_SEC = 3.0
CHUNK_MAX_SEC = 15.0          # длиннее — режем принудительно
SILENCE_SEC = 0.6             # пауза, по которой считаем фразу законченной
SILENCE_LEVEL = 0.012         # ниже этого уровня звук считается тишиной

CATEGORIES = ["Без категории", "Клиенты", "Заявки", "Проекты", "Идеи", "Личное"]

HERE = Path(__file__).parent
SAVE_DIR = HERE / "диктовки"
HISTORY_FILE = SAVE_DIR / "history.json"
LEGACY_STATS = SAVE_DIR / "stats.json"
ICON_FILE = HERE / "icon.ico"
ASSETS = HERE / "assets"

# ---------- палитра ----------

BG = "#101014"
CARD = "#1a1a21"
CARD_HI = "#24242e"
LINE = "#2c2c38"
FG = "#f2f2f6"
DIM = "#a0a0ae"
MUTED = "#6e6e7c"
ACCENT = "#7c5cff"
GREEN = "#34d17f"
RED = "#ef4444"
GOLD = "#f5b638"

F = "Segoe UI"


def fmt_duration(seconds: float) -> str:
    seconds = int(seconds)
    if seconds < 60:
        return f"{seconds} сек"
    if seconds < 3600:
        return f"{seconds // 60} мин"
    return f"{seconds // 3600} ч {seconds % 3600 // 60} мин"


def plural(n: int, one: str, few: str, many: str) -> str:
    if 11 <= n % 100 <= 14:
        return many
    last = n % 10
    if last == 1:
        return one
    if 2 <= last <= 4:
        return few
    return many


class DictationApp:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.models: dict[str, WhisperModel] = {}   # ключ -> загруженная модель
        self.mode = DEFAULT_MODE

        self.recording = False
        self.audio_q: queue.Queue = queue.Queue()
        self.stream: sd.InputStream | None = None
        self.worker: threading.Thread | None = None

        self.level = 0.0
        self.levels = deque([0.0] * 26, maxlen=26)
        self.started_at: float | None = None
        self.frame_no = 0

        self.parts: list[str] = []              # черновые куски с лёта
        self.all_frames: list[np.ndarray] = []  # вся запись для точного прохода

        self.entries, self.dropped = self._load_history()
        self.search = ""

        self._load_images()
        self._build_ui()
        self._tick()
        self._ensure_models()

    @property
    def model(self) -> WhisperModel | None:
        """Модель для живых кусков — она же признак готовности."""
        return self.models.get(LIVE_MODEL)

    # ================= картинки =================

    def _load_images(self) -> None:
        """PNG вместо рисования на канве: у tkinter нет сглаживания."""
        self.img: dict[str, tk.PhotoImage] = {}
        try:
            for name in ["btn_idle", "btn_wait"] + [f"btn_rec_{i:02d}"
                                                    for i in range(10)]:
                self.img[name] = tk.PhotoImage(file=str(ASSETS / f"{name}.png"))
        except tk.TclError:
            self.img = {}      # картинок нет — обойдёмся текстовой кнопкой

    # ================= интерфейс =================

    def _build_ui(self) -> None:
        r = self.root
        r.title("Диктовка")
        r.geometry("540x780")
        r.minsize(500, 660)
        r.configure(bg=BG)
        if ICON_FILE.exists():
            try:
                r.iconbitmap(str(ICON_FILE))
            except tk.TclError:
                pass
            r.after(120, self._sharp_icon)

        # Обычный tk.Scrollbar на Windows рисуется системной темой и остаётся
        # белым, что бы ему ни задавали. Тема clam у ttk красится полностью.
        style = ttk.Style()
        style.theme_use("clam")
        style.configure("Dark.Vertical.TScrollbar", troughcolor=CARD,
                        background=LINE, bordercolor=CARD, darkcolor=LINE,
                        lightcolor=LINE, arrowcolor=MUTED, arrowsize=11,
                        relief="flat", borderwidth=0)
        style.map("Dark.Vertical.TScrollbar",
                  background=[("active", ACCENT)])

        head = tk.Frame(r, bg=BG)
        head.pack(fill="x", padx=26, pady=(20, 14))
        tk.Label(head, text="Диктовка", bg=BG, fg=FG,
                 font=(F, 20, "bold")).pack(side="left")

        self.tabs: dict[str, tk.Label] = {}
        strip = tk.Frame(head, bg=CARD)
        strip.pack(side="right")
        for key, label in (("main", "Запись"), ("history", "История"),
                           ("stats", "Статистика")):
            b = tk.Label(strip, text=label, bg=CARD, fg=MUTED, font=(F, 9),
                         padx=13, pady=7, cursor="hand2")
            b.pack(side="left")
            b.bind("<Button-1>", lambda _e, k=key: self.show_tab(k))
            self.tabs[key] = b

        self.body = tk.Frame(r, bg=BG)
        self.body.pack(fill="both", expand=True)

        self.view_main = tk.Frame(self.body, bg=BG)
        self.view_history = tk.Frame(self.body, bg=BG)
        self.view_stats = tk.Frame(self.body, bg=BG)
        self._build_main()
        self._build_history()
        self._build_stats()
        self.show_tab("main")

    def _sharp_icon(self) -> None:
        """Tk растягивает одну картинку на все размеры — в панели задач это
        мылится. Грузим 16 и 32 отдельно и отдаём окну напрямую."""
        try:
            u = ctypes.windll.user32
            hwnd = u.GetParent(self.root.winfo_id()) or self.root.winfo_id()
            path = str(ICON_FILE)
            for which, size in ((0, 16), (1, 32)):   # ICON_SMALL, ICON_BIG
                handle = u.LoadImageW(None, path, 1, size, size, 0x0010)
                if handle:
                    u.SendMessageW(hwnd, 0x0080, which, handle)  # WM_SETICON
        except (AttributeError, OSError):
            pass

    def _chip(self, parent, text, command, active=False):
        c = tk.Label(parent, text=text, bg=ACCENT if active else CARD,
                     fg="#ffffff" if active else DIM, font=(F, 9),
                     padx=12, pady=6, cursor="hand2")
        c.bind("<Button-1>", lambda _e: command())
        return c

    # ---------- вкладка «Запись» ----------

    def _build_main(self) -> None:
        v = self.view_main

        self.btn = tk.Label(v, bg=BG, cursor="hand2")
        if self.img:
            self.btn.config(image=self.img["btn_wait"])
        else:
            self.btn.config(text="ГОВОРИТЬ", bg=CARD, fg=FG,
                            font=(F, 14, "bold"), padx=40, pady=30)
        self.btn.pack(pady=(4, 0))
        self.btn.bind("<Button-1>", lambda _e: self.toggle())

        self.timer = tk.Label(v, text="", bg=BG, fg=FG, font=(F, 15, "bold"),
                              height=1)
        self.timer.pack()

        self.meter = tk.Canvas(v, width=420, height=44, bg=BG,
                               highlightthickness=0)
        self.meter.pack()
        self.bars = []
        gap, bw = 15, 6
        x0 = (420 - (len(self.levels) * gap - (gap - bw))) / 2
        for i in range(len(self.levels)):
            x = x0 + i * gap
            self.bars.append(self.meter.create_rectangle(
                x, 20, x + bw, 24, fill=CARD_HI, outline=""))

        self.status = tk.Label(v, text="Загружаю модель...", bg=BG, fg=MUTED,
                               font=(F, 10), wraplength=460)
        self.status.pack(pady=(0, 10))

        speed = tk.Frame(v, bg=BG)
        speed.pack(pady=(0, 10))
        tk.Label(speed, text="Режим", bg=BG, fg=MUTED,
                 font=(F, 9)).pack(side="left", padx=(0, 8))
        self.chip_fast = self._chip(speed, "Быстро",
                                    lambda: self.set_speed(True),
                                    DEFAULT_MODE == "fast")
        self.chip_fast.pack(side="left", padx=2)
        self.chip_exact = self._chip(speed, "Точно",
                                     lambda: self.set_speed(False),
                                     DEFAULT_MODE == "exact")
        self.chip_exact.pack(side="left", padx=2)

        wrap = tk.Frame(v, bg=CARD)
        wrap.pack(fill="both", expand=True, padx=26)
        self.text = tk.Text(wrap, bg=CARD, fg=FG, insertbackground=FG,
                            font=(F, 11), relief="flat", wrap="word",
                            padx=14, pady=12, height=6, borderwidth=0,
                            highlightthickness=0)
        bar = ttk.Scrollbar(wrap, command=self.text.yview,
                            style="Dark.Vertical.TScrollbar")
        self.text.config(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y", padx=(0, 5), pady=6)
        self.text.pack(side="left", fill="both", expand=True)

        row = tk.Frame(v, bg=BG)
        row.pack(fill="x", padx=26, pady=(12, 18))
        for label, cmd in (("Копировать", self.copy_all),
                           ("В историю", self.save_now),
                           ("Очистить", self.clear)):
            self._flat(row, label, cmd).pack(side="left", expand=True,
                                             fill="x", padx=3)

    def _flat(self, parent, label, command) -> tk.Label:
        b = tk.Label(parent, text=label, bg=CARD, fg=FG, font=(F, 9),
                     pady=10, cursor="hand2")
        b.bind("<Button-1>", lambda _e: command())
        b.bind("<Enter>", lambda _e: b.config(bg=CARD_HI))
        b.bind("<Leave>", lambda _e: b.config(bg=CARD))
        return b

    def set_speed(self, fast: bool) -> None:
        if self.recording:
            return                      # на ходу модель не меняем
        self.mode = "fast" if fast else "exact"
        self.chip_fast.config(bg=ACCENT if fast else CARD,
                              fg="#ffffff" if fast else DIM)
        self.chip_exact.config(bg=CARD if fast else ACCENT,
                               fg=DIM if fast else "#ffffff")
        self._ensure_models()

    # ---------- вкладка «История» ----------

    def _build_history(self) -> None:
        v = self.view_history

        top = tk.Frame(v, bg=BG)
        top.pack(fill="x", padx=26, pady=(0, 10))
        box = tk.Frame(top, bg=CARD)
        box.pack(fill="x")
        self.search_var = tk.StringVar()
        self.search_var.trace_add("write", lambda *_: self.render_history())
        tk.Label(box, text="Поиск", bg=CARD, fg=MUTED,
                 font=(F, 10)).pack(side="left", padx=(14, 8), pady=10)
        tk.Entry(box, textvariable=self.search_var, bg=CARD, fg=FG,
                 insertbackground=FG, font=(F, 10), relief="flat",
                 highlightthickness=0).pack(side="left", fill="x", expand=True,
                                            padx=(0, 14), pady=10)

        filt = tk.Frame(v, bg=BG)
        filt.pack(fill="x", padx=26, pady=(0, 10))
        self.only_fav = tk.BooleanVar(value=False)
        self.fav_chip = self._chip(
            filt, "★  только избранное",
            lambda: (self.only_fav.set(not self.only_fav.get()),
                     self.render_history()))
        self.fav_chip.pack(side="left")
        self.hist_count = tk.Label(filt, text="", bg=BG, fg=MUTED, font=(F, 9))
        self.hist_count.pack(side="right")

        holder = tk.Frame(v, bg=BG)
        holder.pack(fill="both", expand=True, padx=26, pady=(0, 18))
        self.hist_canvas = tk.Canvas(holder, bg=BG, highlightthickness=0)
        sb = ttk.Scrollbar(holder, command=self.hist_canvas.yview,
                           style="Dark.Vertical.TScrollbar")
        self.hist_canvas.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y", padx=(6, 0))
        self.hist_canvas.pack(side="left", fill="both", expand=True)

        self.hist_inner = tk.Frame(self.hist_canvas, bg=BG)
        self.hist_win = self.hist_canvas.create_window(
            (0, 0), window=self.hist_inner, anchor="nw")
        self.hist_inner.bind(
            "<Configure>",
            lambda _e: self.hist_canvas.configure(
                scrollregion=self.hist_canvas.bbox("all")))
        self.hist_canvas.bind(
            "<Configure>",
            lambda e: self.hist_canvas.itemconfig(self.hist_win, width=e.width))
        self.hist_canvas.bind_all(
            "<MouseWheel>",
            lambda e: (self.hist_canvas.yview_scroll(
                -int(e.delta / 120), "units")
                if self.view_history.winfo_ismapped() else None))

    def render_history(self) -> None:
        for w in self.hist_inner.winfo_children():
            w.destroy()

        needle = self.search_var.get().strip().lower()
        rows = [e for e in reversed(self.entries)
                if (not self.only_fav.get() or e["favorite"])
                and (not needle or needle in e["text"].lower()
                     or needle in e["category"].lower())]

        self.fav_chip.config(bg=ACCENT if self.only_fav.get() else CARD,
                             fg="#ffffff" if self.only_fav.get() else DIM)
        total = len(self.entries)
        self.hist_count.config(
            text=f"{len(rows)} из {total} {plural(total, 'записи', 'записей', 'записей')}")

        if not rows:
            tk.Label(self.hist_inner,
                     text="Пусто. Наговори что-нибудь — записи появятся здесь.",
                     bg=BG, fg=MUTED, font=(F, 10)).pack(pady=30)
            return

        for entry in rows[:120]:
            self._history_card(entry)

    def _history_card(self, entry: dict) -> None:
        card = tk.Frame(self.hist_inner, bg=CARD)
        card.pack(fill="x", pady=(0, 8))

        top = tk.Frame(card, bg=CARD)
        top.pack(fill="x", padx=14, pady=(11, 4))

        star = tk.Label(top, text="★" if entry["favorite"] else "☆", bg=CARD,
                        fg=GOLD if entry["favorite"] else MUTED,
                        font=(F, 13), cursor="hand2")
        star.pack(side="left", padx=(0, 10))
        star.bind("<Button-1>", lambda _e: self.toggle_favorite(entry))

        tk.Label(top, text=entry["datetime"], bg=CARD, fg=MUTED,
                 font=(F, 9)).pack(side="left")

        for label, cmd in (("удалить", lambda: self.delete_entry(entry)),
                           ("копировать", lambda: self.copy_entry(entry))):
            b = tk.Label(top, text=label, bg=CARD, fg=MUTED, font=(F, 8),
                         cursor="hand2")
            b.pack(side="right", padx=(10, 0))
            b.bind("<Button-1>", lambda _e, c=cmd: c())

        var = tk.StringVar(value=entry["category"])
        menu = tk.OptionMenu(top, var, *CATEGORIES,
                             command=lambda value, e=entry:
                             self.set_category(e, value))
        menu.config(bg=CARD_HI, fg=DIM, font=(F, 8), relief="flat",
                    highlightthickness=0, activebackground=ACCENT,
                    activeforeground="#ffffff", borderwidth=0, padx=8, pady=1,
                    indicatoron=0, width=12)
        menu["menu"].config(bg=CARD_HI, fg=FG, font=(F, 9), relief="flat",
                            activebackground=ACCENT, borderwidth=0)
        menu.pack(side="right", padx=(10, 0))

        tk.Label(card, text=entry["text"], bg=CARD, fg=FG, font=(F, 10),
                 wraplength=400, justify="left", anchor="w").pack(
            fill="x", padx=14, pady=(0, 12))

    # ---------- вкладка «Статистика» ----------

    def _build_stats(self) -> None:
        v = self.view_stats
        self.cards: dict[str, tk.Label] = {}
        self.captions: dict[str, tk.Label] = {}

        def card_row(keys):
            row = tk.Frame(v, bg=BG)
            row.pack(fill="x", padx=22, pady=(0, 10))
            for key, caption in keys:
                card = tk.Frame(row, bg=CARD)
                card.pack(side="left", expand=True, fill="both", padx=4)
                value = tk.Label(card, text="—", bg=CARD, fg=FG,
                                 font=(F, 18, "bold"))
                value.pack(pady=(15, 0))
                cap = tk.Label(card, text=caption, bg=CARD, fg=MUTED,
                               font=(F, 8))
                cap.pack(pady=(0, 14))
                self.cards[key] = value
                self.captions[key] = cap

        tk.Label(v, text="СЕГОДНЯ", bg=BG, fg=MUTED,
                 font=(F, 8, "bold")).pack(anchor="w", padx=26, pady=(4, 8))
        card_row([("t_n", "диктовок"), ("t_w", "слов"), ("t_s", "записи")])

        tk.Label(v, text="ВСЕГО", bg=BG, fg=MUTED,
                 font=(F, 8, "bold")).pack(anchor="w", padx=26, pady=(8, 8))
        card_row([("a_n", "диктовок"), ("a_w", "слов"), ("a_s", "записи")])

        saved = tk.Frame(v, bg=CARD)
        saved.pack(fill="x", padx=26, pady=(8, 0))
        self.cards["saved"] = tk.Label(saved, text="—", bg=CARD, fg=GREEN,
                                       font=(F, 18, "bold"))
        self.cards["saved"].pack(pady=(15, 0))
        tk.Label(saved, text=f"сэкономлено против набора руками (~{TYPING_WPM} слов/мин)",
                 bg=CARD, fg=MUTED, font=(F, 8)).pack(pady=(0, 14))

        tk.Label(v, text="ПОСЛЕДНИЕ 7 ДНЕЙ", bg=BG, fg=MUTED,
                 font=(F, 8, "bold")).pack(anchor="w", padx=26, pady=(20, 8))
        self.chart = tk.Canvas(v, height=150, bg=BG, highlightthickness=0)
        self.chart.pack(fill="x", padx=26)
        self.chart.bind("<Configure>", lambda _e: self._draw_chart())

        self.hint = tk.Label(v, text="", bg=BG, fg=MUTED, font=(F, 9),
                             wraplength=460, justify="center")
        self.hint.pack(pady=(16, 18))

    def show_tab(self, key: str) -> None:
        for k, b in self.tabs.items():
            on = k == key
            b.config(bg=ACCENT if on else CARD, fg="#ffffff" if on else MUTED)
        for view in (self.view_main, self.view_history, self.view_stats):
            view.pack_forget()
        if key == "history":
            self.render_history()
            self.view_history.pack(fill="both", expand=True)
        elif key == "stats":
            self.refresh_stats()
            self.view_stats.pack(fill="both", expand=True)
        else:
            self.view_main.pack(fill="both", expand=True)

    # ================= история =================

    def _load_history(self) -> tuple[list[dict], int]:
        entries: list[dict] = []
        if HISTORY_FILE.exists():
            try:
                entries = json.loads(
                    HISTORY_FILE.read_text(encoding="utf-8")).get("entries", [])
            except (json.JSONDecodeError, OSError):
                entries = []
        elif LEGACY_STATS.exists():
            try:      # переносим счётчики из старой версии, чтобы не обнулять
                for s in json.loads(
                        LEGACY_STATS.read_text(encoding="utf-8")).get("sessions", []):
                    entries.append({
                        "id": f"{s['date']}{s['time']}".replace("-", "").replace(":", ""),
                        "datetime": f"{s['date']} {s['time']}",
                        "text": "", "seconds": s.get("seconds", 0),
                        "words": s.get("words", 0), "favorite": False,
                        "category": CATEGORIES[0]})
            except (json.JSONDecodeError, OSError, KeyError):
                pass

        cutoff = (dt.date.today() - dt.timedelta(days=RETENTION_DAYS)).isoformat()
        kept = [e for e in entries
                if e.get("favorite") or e.get("datetime", "")[:10] >= cutoff]
        dropped = len(entries) - len(kept)
        if dropped:
            self._write_history(kept)
        return kept, dropped

    @staticmethod
    def _write_history(entries: list[dict]) -> None:
        try:
            SAVE_DIR.mkdir(exist_ok=True)
            HISTORY_FILE.write_text(
                json.dumps({"entries": entries}, ensure_ascii=False, indent=1),
                encoding="utf-8")
        except OSError:
            pass          # не смогли записать — текст всё равно уже на экране

    def _add_entry(self, text: str, seconds: float) -> None:
        now = dt.datetime.now()
        self.entries.append({
            "id": f"{now:%Y%m%d%H%M%S}",
            "datetime": f"{now:%Y-%m-%d %H:%M}",
            "text": text,
            "seconds": round(seconds, 1),
            "words": len(text.split()),
            "favorite": False,
            "category": CATEGORIES[0],
        })
        self._write_history(self.entries)

    def toggle_favorite(self, entry: dict) -> None:
        entry["favorite"] = not entry["favorite"]
        self._write_history(self.entries)
        self.render_history()

    def set_category(self, entry: dict, value: str) -> None:
        entry["category"] = value
        self._write_history(self.entries)

    def delete_entry(self, entry: dict) -> None:
        self.entries = [e for e in self.entries if e is not entry]
        self._write_history(self.entries)
        self.render_history()

    def copy_entry(self, entry: dict) -> None:
        self.root.clipboard_clear()
        self.root.clipboard_append(entry["text"])

    # ================= статистика =================

    def refresh_stats(self) -> None:
        today = f"{dt.date.today():%Y-%m-%d}"
        rows_today = [e for e in self.entries if e["datetime"][:10] == today]

        def totals(rows):
            return (len(rows), sum(r["words"] for r in rows),
                    sum(r["seconds"] for r in rows))

        t_n, t_w, t_s = totals(rows_today)
        a_n, a_w, a_s = totals(self.entries)

        for key, value in (("t_n", t_n), ("t_w", t_w),
                           ("a_n", a_n), ("a_w", a_w)):
            self.cards[key].config(text=str(value))
            words = key.endswith("_w")
            self.captions[key].config(text=plural(
                value,
                "слово" if words else "диктовка",
                "слова" if words else "диктовки",
                "слов" if words else "диктовок"))

        self.cards["t_s"].config(text=fmt_duration(t_s))
        self.cards["a_s"].config(text=fmt_duration(a_s))
        self.cards["saved"].config(
            text=fmt_duration(max(0.0, a_w / TYPING_WPM * 60 - a_s)))

        favs = sum(1 for e in self.entries if e["favorite"])
        note = (f"В избранном {favs} "
                f"{plural(favs, 'запись', 'записи', 'записей')} — они хранятся вечно. "
                f"Остальные удаляются через {RETENTION_DAYS} дней.")
        if self.dropped:
            note += f" При запуске удалено старых: {self.dropped}."
        self.hint.config(text=note)
        self._draw_chart()

    def _draw_chart(self) -> None:
        c = self.chart
        width = c.winfo_width()
        if width < 50:
            return                 # ещё не разложено, <Configure> позовёт снова
        c.delete("all")
        height = 150

        today = dt.date.today()
        days = [today - dt.timedelta(days=i) for i in range(6, -1, -1)]
        by_day: dict[str, int] = {}
        for e in self.entries:
            key = e["datetime"][:10]
            by_day[key] = by_day.get(key, 0) + e["words"]
        values = [by_day.get(d.isoformat(), 0) for d in days]
        top = max(values) or 1

        slot = width / 7
        bw = min(36, slot * 0.5)
        names = ["пн", "вт", "ср", "чт", "пт", "сб", "вс"]
        for i, (day, value) in enumerate(zip(days, values)):
            cx = slot * (i + 0.5)
            bar_h = 8 + (height - 46) * (value / top)
            y1 = height - 26
            c.create_rectangle(cx - bw / 2, y1 - bar_h, cx + bw / 2, y1,
                               fill=ACCENT if value else LINE, outline="")
            if value:
                c.create_text(cx, y1 - bar_h - 9, text=str(value), fill=FG,
                              font=(F, 8))
            c.create_text(cx, height - 12, text=names[day.weekday()],
                          fill=MUTED, font=(F, 8))

    # ================= модель =================

    def _ensure_models(self) -> None:
        """Грузит недостающие модели в фоне, окно при этом живое."""
        needed = [LIVE_MODEL] + (["exact"] if self.mode == "exact" else [])
        missing = [k for k in dict.fromkeys(needed) if k not in self.models]
        if not missing:
            self._ready()
            return
        if LIVE_MODEL in missing:
            self._status("Загружаю модель распознавания...")
            if self.img:
                self.btn.config(image=self.img["btn_wait"])
        for key in missing:
            threading.Thread(target=self._load_model, args=(key,),
                             daemon=True).start()

    def _load_model(self, key: str) -> None:
        try:
            model = WhisperModel(MODELS[key], device="cpu",
                                 compute_type="int8", cpu_threads=4)
            # первый прогон всегда медленный — прогреваем на тишине,
            # чтобы первая настоящая фраза распозналась быстро
            list(model.transcribe(np.zeros(SAMPLE_RATE, dtype=np.float32),
                                  language=LANGUAGE, beam_size=1)[0])
        except Exception as exc:
            message = str(exc)
            self.root.after(0, lambda: self._status(
                f"Модель не загрузилась: {message}", RED))
            return
        self.models[key] = model
        if key == LIVE_MODEL:
            self.root.after(0, self._ready)

    def _ready(self) -> None:
        self._status("Нажми кнопку и говори — текст появится сразу")
        if self.img:
            self.btn.config(image=self.img["btn_idle"])

    def _status(self, text: str, colour: str = MUTED) -> None:
        self.status.config(text=text, fg=colour)

    # ================= запись на лету =================

    def toggle(self) -> None:
        if self.model is None:
            return
        self.stop() if self.recording else self.start()

    def start(self) -> None:
        while not self.audio_q.empty():
            self.audio_q.get_nowait()
        self.parts = []
        self.all_frames = []
        self.text.delete("1.0", "end")

        def callback(indata, _frames, _time, _status):
            block = indata.copy()
            self.audio_q.put(block)
            self.level = float(min(1.0, np.sqrt(np.abs(block).mean()) * 3.2))

        try:
            self.stream = sd.InputStream(samplerate=SAMPLE_RATE, channels=1,
                                         dtype="float32", callback=callback)
            self.stream.start()
        except Exception as exc:
            self._status(f"Микрофон недоступен: {exc}", RED)
            return

        self.recording = True
        self.started_at = dt.datetime.now().timestamp()
        self._status("Говори — текст появляется по ходу", RED)
        self.worker = threading.Thread(target=self._stream_worker, daemon=True)
        self.worker.start()

    def stop(self) -> None:
        """Останавливаем микрофон; поток-работник сам дочитает очередь."""
        self.recording = False
        self.level = 0.0
        self.timer.config(text="")
        if self.stream is not None:
            self.stream.stop()
            self.stream.close()
            self.stream = None
        if self.img:
            self.btn.config(image=self.img["btn_wait"])
        self._status("Дораспознаю хвост...")

    def _stream_worker(self) -> None:
        """Копит звук и отдаёт его на распознавание кусками по паузам."""
        buf: list[np.ndarray] = []
        buf_sec = silence = 0.0

        while self.recording or not self.audio_q.empty():
            try:
                block = self.audio_q.get(timeout=0.1)
            except queue.Empty:
                continue
            buf.append(block)
            self.all_frames.append(block)      # копим всё для точного прохода
            seconds = len(block) / SAMPLE_RATE
            buf_sec += seconds
            rms = float(np.sqrt(np.mean(np.square(block))))
            silence = silence + seconds if rms < SILENCE_LEVEL else 0.0

            if buf_sec >= CHUNK_MIN_SEC and (silence >= SILENCE_SEC
                                             or buf_sec >= CHUNK_MAX_SEC):
                self._flush(buf)
                buf, buf_sec, silence = [], 0.0, 0.0

        if buf_sec > 0.4:
            self._flush(buf)
        self.root.after(0, self._finish)

    @staticmethod
    def _run(model: WhisperModel, audio: np.ndarray) -> str:
        segments, _ = model.transcribe(
            audio, language=LANGUAGE,
            beam_size=1,                       # шире луч качества не добавляет
            condition_on_previous_text=False,  # быстрее и без зацикливаний
            vad_filter=True,                   # без него вдвое медленнее
            vad_parameters={"min_silence_duration_ms": 400},
        )
        return " ".join(s.text.strip() for s in segments).strip()

    def _flush(self, buf: list[np.ndarray]) -> None:
        model = self.models.get(LIVE_MODEL)
        if model is None:
            return
        audio = np.concatenate(buf, axis=0).flatten().astype(np.float32)
        try:
            piece = self._run(model, audio)
        except Exception:
            return
        if piece:
            self.root.after(0, lambda: self._append(piece))

    def _append(self, piece: str) -> None:
        self.parts.append(piece)
        self.text.insert("end", ("" if self.text.get("1.0", "end").strip() == ""
                                 else " ") + piece)
        self.text.see("end")

    def _finish(self) -> None:
        """Черновик готов. В режиме «Точно» запускаем второй проход."""
        elapsed = (dt.datetime.now().timestamp() - self.started_at
                   if self.started_at else 0.0)
        self.started_at = None

        draft = " ".join(self.parts).strip()
        if not draft:
            self._ready()
            self.all_frames = []
            self._status("Речь не распознана — говори чуть громче", RED)
            return

        exact = self.models.get("exact")
        if self.mode == "exact" and exact is not None and self.all_frames:
            self._status("Уточняю текст целиком...")
            audio = np.concatenate(self.all_frames, axis=0).flatten()
            self.all_frames = []
            threading.Thread(
                target=self._refine,
                args=(exact, audio.astype(np.float32), draft, elapsed),
                daemon=True).start()
            return

        self.all_frames = []
        self._commit(draft, elapsed)

    def _refine(self, model: WhisperModel, audio: np.ndarray,
                draft: str, elapsed: float) -> None:
        try:
            text = self._run(model, audio) or draft
        except Exception:
            text = draft                 # не вышло уточнить — черновик не теряем
        self.root.after(0, lambda: self._replace_and_commit(text, elapsed))

    def _replace_and_commit(self, text: str, elapsed: float) -> None:
        self.text.delete("1.0", "end")
        self.text.insert("1.0", text)
        self._commit(text, elapsed)

    def _commit(self, text: str, elapsed: float) -> None:
        self._ready()
        self.root.clipboard_clear()
        self.root.clipboard_append(text)
        self._add_entry(text, elapsed)
        words = len(text.split())
        self._status(f"{words} {plural(words, 'слово', 'слова', 'слов')} — "
                     f"в буфере и в истории", GREEN)

    # ================= анимация =================

    def _tick(self) -> None:
        self.levels.append(self.level if self.recording else 0.0)
        for bar, value in zip(self.bars, self.levels):
            half = 2 + value * 19
            x1, _, x2, _ = self.meter.coords(bar)
            self.meter.coords(bar, x1, 22 - half, x2, 22 + half)
            self.meter.itemconfig(bar, fill=RED if value > 0.02 else CARD_HI)

        if self.recording:
            self.frame_no += 1
            if self.img:
                self.btn.config(image=self.img[f"btn_rec_{self.frame_no % 10:02d}"])
            if self.started_at:
                secs = int(dt.datetime.now().timestamp() - self.started_at)
                self.timer.config(text=f"{secs // 60:02d}:{secs % 60:02d}")

        self.root.after(60, self._tick)

    # ================= кнопки =================

    def copy_all(self) -> None:
        content = self.text.get("1.0", "end").strip()
        if not content:
            return
        self.root.clipboard_clear()
        self.root.clipboard_append(content)
        self._status("Скопировано", GREEN)

    def save_now(self) -> None:
        """Ручное сохранение — если текст правили руками после диктовки."""
        content = self.text.get("1.0", "end").strip()
        if not content:
            return
        self._add_entry(content, 0.0)
        self._status("Добавлено в историю", GREEN)

    def clear(self) -> None:
        self.text.delete("1.0", "end")
        self.parts = []
        self._status("Нажми кнопку и говори")


def main() -> None:
    try:      # своя иконка на панели задач вместо питоновской
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
            "istok.dictation")
    except (AttributeError, OSError):
        pass
    root = tk.Tk()
    DictationApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
