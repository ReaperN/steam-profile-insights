"""Tkinter dashboard for Steam reviews and achievement progress."""

import ctypes
import sys
import tkinter as tk
from collections.abc import Mapping
from ctypes import wintypes
from dataclasses import dataclass
from datetime import datetime
from functools import partial
from tkinter import ttk

from .logging_utils import log
from .models import AchievementResult, Game, local_played_time

BACKGROUND = "#11151B"
PANEL = "#191F28"
PANEL_HIGHLIGHT = "#202834"
TEXT = "#E8EDF4"
MUTED = "#93A0B1"
ACCENT = "#2943AB"
ACCENT_HOVER = "#3D5DC5"
ACCENT_TEXT = "#9293F4"
GREEN = "#48D6A0"
AMBER = "#E7B45A"

PROGRESS_MESSAGES = (
    "First steps",
    "Getting started",
    "Finding your feet",
    "Building momentum",
    "On your way",
    "Making progress",
    "Gaining ground",
    "Going strong",
    "Approaching halfway",
    "Almost halfway",
    "Halfway there",
    "Past halfway",
    "Solid progress",
    "Making headway",
    "Well underway",
    "Three quarters done",
    "Home stretch",
    "Almost there",
    "Finish in sight",
    "Final stretch",
)
DEFAULT_THRESHOLD = 90
ALL_YEARS = "Alle"
UNKNOWN_YEAR = "Nicht verfügbar"


def _year_matches(year: int | None, selected: str) -> bool:
    """Match an optional year against a filter selection."""
    return (
        selected == ALL_YEARS
        or (selected == UNKNOWN_YEAR and year is None)
        or (year is not None and selected == str(year))
    )


def configure_windows_title_bar(root: tk.Tk) -> None:
    """Apply a dark native title bar when the Windows compositor supports it."""
    if sys.platform != "win32":
        return

    root.update_idletasks()
    try:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        dwm = ctypes.WinDLL("dwmapi", use_last_error=True)
    except OSError as error:
        log(
            f"Native title bar styling unavailable: {error}",
            source="dashboard",
            level="warning",
        )
        return

    user32.GetParent.argtypes = [wintypes.HWND]
    user32.GetParent.restype = wintypes.HWND
    hwnd = user32.GetParent(root.winfo_id())
    if not hwnd:
        log("Native title bar window not found.", source="dashboard", level="warning")
        return

    dwm.DwmSetWindowAttribute.argtypes = [
        wintypes.HWND,
        wintypes.DWORD,
        ctypes.c_void_p,
        wintypes.DWORD,
    ]
    dwm.DwmSetWindowAttribute.restype = ctypes.c_long

    def set_attribute(attribute: int, value: int) -> int:
        """Set a four-byte DWM attribute and return its HRESULT."""
        native_value = wintypes.DWORD(value)
        return dwm.DwmSetWindowAttribute(
            hwnd, attribute, ctypes.byref(native_value), ctypes.sizeof(native_value)
        )

    def colorref(color: str) -> int:
        """Convert a Tk RGB hex color to a Windows COLORREF."""
        red, green, blue = bytes.fromhex(color.removeprefix("#"))
        return red | green << 8 | blue << 16

    if (result := set_attribute(20, 1)) != 0:
        log(
            f"Native dark title bar unavailable (HRESULT 0x{result & 0xFFFFFFFF:08X}).",
            source="dashboard",
            level="warning",
        )

    # Windows 11 supports explicit caption and text colors even in light mode.
    if (result := set_attribute(36, colorref(TEXT))) != 0:
        log(
            "Native title bar colors unavailable "
            f"(HRESULT 0x{result & 0xFFFFFFFF:08X}).",
            source="dashboard",
            level="warning",
        )
        return
    if (result := set_attribute(35, colorref(BACKGROUND))) != 0:
        reset_result = set_attribute(36, 0xFFFFFFFF)
        log(
            "Native title bar background unavailable "
            f"(HRESULT 0x{result & 0xFFFFFFFF:08X}); "
            f"text color reset HRESULT 0x{reset_result & 0xFFFFFFFF:08X}.",
            source="dashboard",
            level="warning",
        )


def _scroll_vertical(widget: tk.Misc, *args: str) -> None:
    """Forward scrollbar commands to a widget's vertical view."""
    widget.tk.call(str(widget), "yview", *args)


def _update_scrollbar(
    scrollbar: ttk.Scrollbar, first: float | str, last: float | str
) -> None:
    """Show the scrollbar only while the widget has hidden vertical content."""
    scrollbar.set(float(first), float(last))
    needed = float(first) > 0.0 or float(last) < 1.0
    if needed and not scrollbar.winfo_manager():
        scrollbar.grid()
    elif not needed and scrollbar.winfo_manager():
        scrollbar.grid_remove()


class DashboardUnavailableError(RuntimeError):
    """Raised when a desktop dashboard cannot be initialized."""


@dataclass(frozen=True, slots=True)
class ReviewRow:
    """Review entry prepared for display."""

    appid: int
    game_name: str
    text: str


@dataclass(frozen=True, slots=True)
class AchievementRow:
    """Per-game achievement totals and playtime for dashboard views."""

    appid: int
    game_name: str
    total: int | None
    unlocked: int | None
    playtime_minutes: int

    @property
    def completion(self) -> float | None:
        """Return the completion percentage when totals are available."""
        if self.total is None or self.unlocked is None or self.total <= 0:
            return None
        return min(self.unlocked / self.total * 100, 100)


def achievement_status(row: AchievementRow, threshold: int) -> str:
    """Classify a game's progress using the configured near-complete threshold."""
    if row.total is None or row.unlocked is None:
        return "Unavailable"
    if row.total == 0 and row.unlocked == 0:
        return "No achievements"
    if row.total < 0 or row.unlocked < 0 or row.total == 0:
        return "Unavailable"
    if row.unlocked >= row.total:
        return "Completed"
    progress = row.completion
    if progress is not None and progress >= threshold:
        return "Nearly complete"
    if progress is not None and row.unlocked > 0:
        return _progress_status(int(progress // 5), threshold)
    return "Not started"


def _progress_status(index: int, threshold: int) -> str:
    """Label a five-percent progress interval, capped by the threshold."""
    lower = ">0" if index == 0 else str(index * 5)
    upper = min((index + 1) * 5, threshold)
    return f"{PROGRESS_MESSAGES[index]} ({lower}-<{upper}%)"


def achievement_statuses(threshold: int) -> tuple[str, ...]:
    """Return selectable progress statuses for a valid threshold."""
    return (
        "All",
        "Not started",
        "Started",
        *(_progress_status(index, threshold) for index in range((threshold + 4) // 5)),
        "Nearly complete",
        "Completed",
        "No achievements",
        "Unavailable",
    )


class InsightsDashboard:
    """Render reviews and achievement progress in a desktop window."""

    def __init__(
        self,
        root: tk.Tk,
        reviews: dict[int, str],
        games: list[Game],
        achievements_map: dict[int, AchievementResult],
        review_game_names: Mapping[int, str] | None = None,
    ) -> None:
        """Prepare display rows and build the dashboard for the supplied data."""
        self.root = root
        self.root.title("Steam Profile Insights")
        self.root.geometry("1180x800")
        self.root.minsize(900, 620)
        self.root.configure(bg=BACKGROUND)
        configure_windows_title_bar(self.root)
        self._configure_styles()

        game_names = dict(review_game_names or {})
        game_names.update({game["appid"]: game["name"] for game in games})
        self.review_rows = [
            ReviewRow(appid, game_names.get(appid, f"App {appid}"), text)
            for appid, text in reviews.items()
        ]
        self.achievement_rows: list[AchievementRow] = []
        self.played_games = games
        for game in games:
            if game.get("recent_only"):
                continue
            result = achievements_map.get(game["appid"])
            self.achievement_rows.append(
                AchievementRow(
                    appid=game["appid"],
                    game_name=game["name"],
                    total=result.total if result is not None else None,
                    unlocked=result.unlocked if result is not None else None,
                    playtime_minutes=game["playtime_forever"],
                )
            )
        self.review_search = tk.StringVar(root)
        self.achievement_search = tk.StringVar(root)
        self.played_search = tk.StringVar(root)
        self.played_year_filter = tk.StringVar(root, value=ALL_YEARS)
        self.release_year_filter = tk.StringVar(root, value=ALL_YEARS)
        self.played_summary = tk.StringVar(root)
        self.status_filter = tk.StringVar(root, value="All")
        self.threshold = tk.StringVar(root, value=str(DEFAULT_THRESHOLD))
        self.achievement_summary = tk.StringVar(root)
        self._sort_column = "progress"
        self._sort_descending = True
        self._played_sort_column = "last_played"
        self._played_sort_descending = True
        self.metric_values: dict[str, tk.Label] = {}
        self.metric_details: dict[str, tk.Label] = {}

        content = tk.Frame(root, bg=BACKGROUND)
        content.pack(fill=tk.BOTH, expand=True, padx=24, pady=20)
        self._create_header(content)
        self._create_summary_cards(content)
        self.tabs = ttk.Notebook(content)
        self.tabs.pack(fill=tk.BOTH, expand=True)
        self._create_reviews_tab(self.tabs)
        self._create_achievements_tab(self.tabs)
        self._create_played_tab(self.tabs)
        self._populate_reviews()
        self._populate_achievements()
        self._populate_played()

    def _configure_styles(self) -> None:
        """Style the native widgets to match the dashboard."""
        style = ttk.Style(self.root)
        style.theme_use("clam")
        style.configure(
            ".",
            background=BACKGROUND,
            foreground=TEXT,
            font=("Segoe UI", 10),
        )
        style.configure(
            "Treeview",
            background=PANEL,
            fieldbackground=PANEL,
            foreground=TEXT,
            rowheight=32,
            borderwidth=0,
            font=("Segoe UI", 10),
        )
        style.configure(
            "Treeview.Heading",
            background=PANEL_HIGHLIGHT,
            foreground=MUTED,
            font=("Segoe UI Semibold", 9),
            borderwidth=0,
            padding=(10, 9),
        )
        style.map(
            "Treeview.Heading",
            background=[("active", "#303A4A")],
            foreground=[("active", TEXT)],
        )
        style.map(
            "Treeview",
            background=[("selected", "#303A4A")],
            foreground=[("selected", TEXT)],
        )
        style.configure("TNotebook", background=BACKGROUND, borderwidth=0)
        style.configure(
            "TNotebook.Tab",
            background=PANEL,
            foreground=TEXT,
            padding=(18, 8),
            borderwidth=0,
        )
        style.map(
            "TNotebook.Tab",
            background=[("selected", ACCENT), ("active", PANEL_HIGHLIGHT)],
            foreground=[("selected", TEXT), ("active", TEXT)],
        )
        style.configure(
            "TCombobox",
            fieldbackground=PANEL_HIGHLIGHT,
            background=ACCENT,
            foreground=TEXT,
            arrowcolor=TEXT,
            borderwidth=0,
            padding=6,
        )
        style.map(
            "TCombobox",
            fieldbackground=[("readonly", PANEL_HIGHLIGHT)],
            foreground=[("readonly", TEXT)],
            background=[("active", ACCENT_HOVER), ("readonly", ACCENT)],
        )
        style.configure(
            "Vertical.TScrollbar",
            background=PANEL_HIGHLIGHT,
            troughcolor=PANEL,
            arrowcolor=TEXT,
            borderwidth=0,
        )
        style.map("Vertical.TScrollbar", background=[("active", ACCENT_HOVER)])
        self.root.tk.call(
            "option", "add", "*TCombobox*Listbox.background", PANEL_HIGHLIGHT
        )
        self.root.tk.call("option", "add", "*TCombobox*Listbox.foreground", TEXT)
        self.root.tk.call(
            "option", "add", "*TCombobox*Listbox.selectBackground", ACCENT
        )
        self.root.tk.call("option", "add", "*TCombobox*Listbox.selectForeground", TEXT)

    def _create_header(self, parent: tk.Frame) -> None:
        """Add the dashboard title and subtitle."""
        header = tk.Frame(parent, bg=BACKGROUND)
        header.pack(fill=tk.X, pady=(0, 18))
        tk.Label(
            header,
            text="Steam Profile Insights",
            bg=BACKGROUND,
            fg=TEXT,
            font=("Segoe UI", 26, "bold"),
        ).pack(anchor=tk.W)
        tk.Label(
            header,
            text="Your published reviews and achievement progress at a glance",
            bg=BACKGROUND,
            fg=MUTED,
            font=("Segoe UI", 13),
        ).pack(anchor=tk.W, pady=(4, 0))

    def _create_summary_cards(self, parent: tk.Frame) -> None:
        """Create summary cards for counts across the collected data."""
        cards = tk.Frame(parent, bg=BACKGROUND)
        cards.pack(fill=tk.X, pady=(0, 18))
        for column in range(4):
            cards.grid_columnconfigure(column, weight=1, uniform="metric")
        definitions = (
            ("games", "GAMES TRACKED"),
            ("reviews", "PUBLISHED REVIEWS"),
            ("completed", "COMPLETED"),
            ("nearly", "NEARLY COMPLETE"),
        )
        for column, (key, title) in enumerate(definitions):
            card = tk.Frame(cards, bg=PANEL)
            card.grid(
                row=0,
                column=column,
                sticky="nsew",
                padx=(0 if column == 0 else 8, 8),
            )
            tk.Label(
                card,
                text=title,
                bg=PANEL,
                fg=MUTED,
                font=("Segoe UI", 11, "bold"),
            ).pack(anchor=tk.W, padx=16, pady=(12, 0))
            value = tk.Label(
                card,
                text="0",
                bg=PANEL,
                fg=ACCENT_TEXT if key == "nearly" else TEXT,
                font=("Segoe UI", 25, "bold"),
            )
            value.pack(anchor=tk.W, padx=16, pady=(4, 2))
            detail = tk.Label(
                card,
                text="",
                bg=PANEL,
                fg=MUTED,
                font=("Segoe UI", 11),
                anchor=tk.W,
            )
            detail.pack(anchor=tk.W, padx=16, pady=(0, 12))
            self.metric_values[key] = value
            self.metric_details[key] = detail

    def _update_summary_cards(self, threshold: int) -> None:
        """Refresh aggregate counts for the current completion threshold."""
        counts = {
            "games": len(self.achievement_rows),
            "reviews": len(self.review_rows),
            "completed": sum(
                achievement_status(row, threshold) == "Completed"
                for row in self.achievement_rows
            ),
            "nearly": sum(
                achievement_status(row, threshold) == "Nearly complete"
                for row in self.achievement_rows
            ),
        }
        details = {
            "games": "owned games analyzed",
            "reviews": "available for reading",
            "completed": "all achievements unlocked",
            "nearly": f"{threshold}% to <100% progress",
        }
        for key, count in counts.items():
            self.metric_values[key].configure(text=str(count))
            self.metric_details[key].configure(text=details[key])

    def _create_reviews_tab(self, notebook: ttk.Notebook) -> None:
        """Build the searchable review list and selected-review pane."""
        frame = tk.Frame(notebook, bg=BACKGROUND, padx=4, pady=10)
        notebook.add(frame, text="Reviews")
        frame.columnconfigure(0, weight=1)
        frame.rowconfigure(1, weight=1)

        search_frame = tk.Frame(frame, bg=BACKGROUND)
        search_frame.grid(row=0, column=0, sticky="ew", pady=(0, 8))
        tk.Label(
            search_frame,
            text="Search reviews",
            bg=BACKGROUND,
            fg=MUTED,
        ).pack(side=tk.LEFT, padx=(0, 10))
        search = tk.Entry(
            search_frame,
            textvariable=self.review_search,
            bg=PANEL_HIGHLIGHT,
            fg=TEXT,
            insertbackground=TEXT,
            relief=tk.FLAT,
            font=("Segoe UI", 11),
        )
        search.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(8, 0))
        self.review_search.trace_add("write", self._on_review_search)

        review_pane = tk.Frame(frame, bg=BACKGROUND)
        review_pane.grid(row=1, column=0, sticky="nsew")
        review_pane.columnconfigure(0, weight=2)
        review_pane.columnconfigure(1, weight=3)
        review_pane.rowconfigure(0, weight=1)
        list_frame = tk.Frame(review_pane, bg=PANEL)
        list_frame.rowconfigure(1, weight=1)
        list_frame.columnconfigure(0, weight=1)
        tk.Label(
            list_frame,
            text="Published reviews",
            bg=PANEL,
            fg=TEXT,
        ).grid(row=0, column=0, columnspan=2, sticky="w", padx=10, pady=(8, 6))
        self.review_tree = ttk.Treeview(
            list_frame,
            columns=("game", "appid"),
            show="headings",
            selectmode="browse",
        )
        self.review_tree.heading("game", text="Game")
        self.review_tree.heading("appid", text="AppID")
        self.review_tree.column("game", width=650, stretch=True)
        self.review_tree.column("appid", width=100, stretch=False, anchor=tk.E)
        review_scroll = ttk.Scrollbar(list_frame, command=self._review_tree_yview)
        self.review_tree.configure(
            yscrollcommand=partial(_update_scrollbar, review_scroll)
        )
        self.review_tree.grid(
            row=1, column=0, sticky="nsew", padx=(10, 0), pady=(0, 10)
        )
        review_scroll.grid(row=1, column=1, sticky="ns", padx=(0, 4), pady=(0, 10))
        self.review_tree.bind("<<TreeviewSelect>>", self._show_selected_review)
        list_frame.grid(row=0, column=0, sticky="nsew", padx=(0, 8))

        detail_frame = tk.Frame(review_pane, bg=PANEL)
        detail_frame.rowconfigure(1, weight=1)
        detail_frame.columnconfigure(0, weight=1)
        tk.Label(
            detail_frame,
            text="Review text",
            bg=PANEL,
            fg=TEXT,
        ).grid(row=0, column=0, columnspan=2, sticky="w", padx=10, pady=(8, 6))
        self.review_text = tk.Text(
            detail_frame,
            wrap=tk.WORD,
            state=tk.DISABLED,
            height=10,
            padx=12,
            pady=10,
            bg=PANEL_HIGHLIGHT,
            fg=TEXT,
            insertbackground=TEXT,
            selectbackground="#303A4A",
            relief=tk.FLAT,
            font=("Segoe UI", 10),
        )
        text_scroll = ttk.Scrollbar(detail_frame, command=self._review_text_yview)
        self.review_text.configure(
            yscrollcommand=partial(_update_scrollbar, text_scroll)
        )
        self.review_text.grid(
            row=1, column=0, sticky="nsew", padx=(10, 0), pady=(0, 10)
        )
        text_scroll.grid(row=1, column=1, sticky="ns", padx=(0, 4), pady=(0, 10))
        detail_frame.grid(row=0, column=1, sticky="nsew", padx=(8, 0))

    def _create_achievements_tab(self, notebook: ttk.Notebook) -> None:
        """Build the achievement filters, sortable table, and summary."""
        frame = tk.Frame(notebook, bg=BACKGROUND, padx=4, pady=10)
        notebook.add(frame, text="Achievements")
        frame.columnconfigure(0, weight=1)
        frame.rowconfigure(1, weight=1)

        controls = tk.Frame(frame, bg=BACKGROUND)
        controls.grid(row=0, column=0, sticky="ew", pady=(0, 10))
        tk.Label(
            controls,
            text="Search games",
            bg=BACKGROUND,
            fg=MUTED,
        ).pack(side=tk.LEFT)
        search = tk.Entry(
            controls,
            textvariable=self.achievement_search,
            width=18,
            bg=PANEL_HIGHLIGHT,
            fg=TEXT,
            insertbackground=TEXT,
            relief=tk.FLAT,
            font=("Segoe UI", 10),
        )
        search.pack(side=tk.LEFT, padx=(6, 14))
        self.achievement_search.trace_add("write", self._on_achievement_filter)

        tk.Label(
            controls,
            text="Progress",
            bg=BACKGROUND,
            fg=MUTED,
        ).pack(side=tk.LEFT)
        self.status_combobox = ttk.Combobox(
            controls,
            textvariable=self.status_filter,
            values=list(achievement_statuses(DEFAULT_THRESHOLD)),
            state="readonly",
            width=23,
        )
        self.status_combobox.pack(side=tk.LEFT, padx=(6, 14))
        self.status_combobox.bind("<<ComboboxSelected>>", self._on_status_selected)

        tk.Label(
            controls,
            text="Nearly complete from",
            bg=BACKGROUND,
            fg=MUTED,
        ).pack(side=tk.LEFT)
        decrement = tk.Button(
            controls,
            text="-",
            width=3,
            bg=PANEL_HIGHLIGHT,
            activebackground=ACCENT,
            fg=TEXT,
            activeforeground=TEXT,
            relief=tk.FLAT,
            command=lambda: self._adjust_threshold(-1),
        )
        decrement.pack(side=tk.LEFT, padx=(6, 3))
        self.threshold_entry = tk.Entry(
            controls,
            textvariable=self.threshold,
            width=4,
            justify=tk.CENTER,
            bg=PANEL_HIGHLIGHT,
            fg=TEXT,
            insertbackground=TEXT,
            relief=tk.FLAT,
            font=("Segoe UI", 10),
        )
        self.threshold_entry.pack(side=tk.LEFT)
        increment = tk.Button(
            controls,
            text="+",
            width=3,
            bg=PANEL_HIGHLIGHT,
            activebackground=ACCENT,
            fg=TEXT,
            activeforeground=TEXT,
            relief=tk.FLAT,
            command=lambda: self._adjust_threshold(1),
        )
        increment.pack(side=tk.LEFT, padx=(3, 2))
        tk.Label(controls, text="%", bg=BACKGROUND, fg=MUTED).pack(side=tk.LEFT)
        self.threshold.trace_add("write", self._on_achievement_filter)
        self.threshold_entry.bind("<Up>", self._on_threshold_key)
        self.threshold_entry.bind("<Down>", self._on_threshold_key)

        self.achievement_tree = ttk.Treeview(
            frame,
            columns=("game", "unlocked", "total", "progress", "playtime", "status"),
            show="headings",
            selectmode="browse",
        )
        headings = {
            "game": "Game",
            "unlocked": "Unlocked",
            "total": "Total",
            "progress": "Progress",
            "playtime": "Playtime (h)",
            "status": "Status",
        }
        widths = {
            "game": 220,
            "unlocked": 85,
            "total": 65,
            "progress": 95,
            "playtime": 95,
            "status": 220,
        }
        for column, heading in headings.items():
            self.achievement_tree.heading(
                column,
                text=heading,
                command=lambda selected=column: self._sort_achievements(selected),
            )
            self.achievement_tree.column(
                column,
                width=widths[column],
                anchor=tk.W if column in {"game", "status"} else tk.E,
                stretch=column == "game",
            )
        achievement_scroll = ttk.Scrollbar(frame, command=self._achievement_tree_yview)
        self.achievement_tree.configure(
            yscrollcommand=partial(_update_scrollbar, achievement_scroll)
        )
        self.achievement_tree.grid(row=1, column=0, sticky="nsew")
        achievement_scroll.grid(row=1, column=1, sticky="ns")
        self.achievement_tree.tag_configure("Nearly complete", foreground=ACCENT_TEXT)
        self.achievement_tree.tag_configure("Completed", foreground=GREEN)
        self.achievement_tree.tag_configure("Started", foreground=AMBER)
        self.achievement_tree.tag_configure("No achievements", foreground=MUTED)
        self.achievement_tree.tag_configure("Unavailable", foreground=MUTED)

        summary = tk.Label(
            frame,
            textvariable=self.achievement_summary,
            anchor=tk.W,
            bg=BACKGROUND,
            fg=MUTED,
        )
        summary.grid(row=2, column=0, sticky="ew", pady=(8, 0))

    def _on_review_search(self, *_args: str) -> None:
        """Refresh review results when the search variable changes."""
        self._populate_reviews()

    def _create_played_tab(self, notebook: ttk.Notebook) -> None:
        """Create a sortable table of last-played timestamps."""
        frame = tk.Frame(notebook, bg=BACKGROUND, padx=4, pady=10)
        notebook.add(frame, text="Zuletzt gespielt")
        frame.columnconfigure(0, weight=1)
        frame.rowconfigure(1, weight=1)
        controls = tk.Frame(frame, bg=BACKGROUND)
        controls.grid(row=0, column=0, sticky="ew", pady=(0, 10))
        controls.columnconfigure(1, weight=1)
        tk.Label(controls, text="Name / Jahr", bg=BACKGROUND, fg=MUTED).grid(
            row=0, column=0, padx=(0, 6)
        )
        tk.Entry(
            controls,
            textvariable=self.played_search,
            bg=PANEL_HIGHLIGHT,
            fg=TEXT,
            insertbackground=TEXT,
            relief=tk.FLAT,
            font=("Segoe UI", 10),
        ).grid(row=0, column=1, sticky="ew", padx=(0, 12))
        played_years = {
            played.year
            for game in self.played_games
            if (played := local_played_time(game.get("rtime_last_played"))) is not None
        }
        release_years = {
            year
            for game in self.played_games
            if (year := game.get("release_year")) is not None
        }
        for column, label, variable, years in (
            (2, "Zuletzt gespielt", self.played_year_filter, played_years),
            (4, "Veröffentlicht", self.release_year_filter, release_years),
        ):
            tk.Label(controls, text=label, bg=BACKGROUND, fg=MUTED).grid(
                row=0, column=column, padx=(0, 6)
            )
            ttk.Combobox(
                controls,
                textvariable=variable,
                values=(
                    ALL_YEARS,
                    UNKNOWN_YEAR,
                    *map(str, sorted(years, reverse=True)),
                ),
                state="readonly",
                width=17,
            ).grid(row=0, column=column + 1, padx=(0, 12))
        for variable in (
            self.played_search,
            self.played_year_filter,
            self.release_year_filter,
        ):
            variable.trace_add("write", self._on_played_filter)
        self.played_tree = ttk.Treeview(
            frame, columns=("game", "release_year", "last_played"), show="headings"
        )
        for column, heading in (
            ("game", "Game"),
            ("release_year", "Veröffentlicht"),
            ("last_played", "Zuletzt gespielt"),
        ):
            self.played_tree.heading(
                column,
                text=heading,
                command=lambda selected=column: self._sort_played(selected),
            )
        self.played_tree.column("game", width=400, stretch=True)
        self.played_tree.column("release_year", width=145, stretch=False)
        self.played_tree.column("last_played", width=260, stretch=False)
        scrollbar = ttk.Scrollbar(
            frame, command=lambda *args: _scroll_vertical(self.played_tree, *args)
        )
        self.played_tree.configure(yscrollcommand=partial(_update_scrollbar, scrollbar))
        self.played_tree.grid(row=1, column=0, sticky="nsew")
        scrollbar.grid(row=1, column=1, sticky="ns")
        tk.Label(
            frame,
            textvariable=self.played_summary,
            anchor=tk.W,
            bg=BACKGROUND,
            fg=TEXT,
        ).grid(row=2, column=0, sticky="ew", pady=(8, 0))
        tk.Label(
            frame,
            text="Local time (UTC offset) · Recently: within 2 weeks before export",
            anchor=tk.W,
            bg=BACKGROUND,
            fg=MUTED,
        ).grid(row=3, column=0, sticky="ew", pady=(4, 0))

    def _on_played_filter(self, *_args: str) -> None:
        """Refresh the played-games table after a filter change."""
        self._populate_played()

    def _sort_played(self, column: str) -> None:
        """Toggle the sort direction or select a new sort column."""
        if self._played_sort_column == column:
            self._played_sort_descending = not self._played_sort_descending
        else:
            self._played_sort_column = column
            self._played_sort_descending = column != "game"
        self._populate_played()

    def _populate_played(self) -> None:
        """Display timestamps in local time, keeping unavailable values last."""
        rows: list[tuple[Game, datetime | None]] = []
        query = self.played_search.get().casefold().split()
        for game in self.played_games:
            played = local_played_time(game.get("rtime_last_played"))
            played_year = played.year if played is not None else None
            release_year = game.get("release_year")
            searchable = f"{game['name']} {played_year or ''} {release_year or ''}"
            if (
                all(term in searchable.casefold() for term in query)
                and _year_matches(played_year, self.played_year_filter.get())
                and _year_matches(release_year, self.release_year_filter.get())
            ):
                rows.append((game, played))
        if self._played_sort_column == "game":
            rows.sort(
                key=lambda row: row[0]["name"].casefold(),
                reverse=self._played_sort_descending,
            )
        elif self._played_sort_column == "release_year":
            rows.sort(
                key=lambda row: row[0].get("release_year", 0),
                reverse=self._played_sort_descending,
            )
            rows.sort(key=lambda row: row[0].get("release_year") is None)
        else:
            rows.sort(
                key=lambda row: row[0].get("rtime_last_played", 0) if row[1] else 0,
                reverse=self._played_sort_descending,
            )
            rows.sort(key=lambda row: row[1] is None)
        for item in self.played_tree.get_children():
            self.played_tree.delete(item)
        for game, played in rows:
            self.played_tree.insert(
                "",
                tk.END,
                iid=str(game["appid"]),
                values=(
                    game["name"],
                    game.get("release_year", UNKNOWN_YEAR),
                    played.strftime("%Y-%m-%d %H:%M:%S %z")
                    if played is not None
                    else (
                        "Nicht verfügbar (kürzlich)"
                        if game.get("recent_only")
                        else "Nicht verfügbar"
                    ),
                ),
            )
        owned = [game for game in self.played_games if not game.get("recent_only")]
        played_count = sum(game["playtime_forever"] > 0 for game in owned)
        self.played_summary.set(
            f"Bibliothek: {played_count} von {len(owned)} Spielen gespielt "
            f"· Treffer: {len(rows)}"
        )

    def _populate_reviews(self) -> None:
        """Filter review rows and select the first visible result."""
        query = self.review_search.get().casefold().strip()
        for item in self.review_tree.get_children():
            self.review_tree.delete(item)
        for index, row in enumerate(self.review_rows):
            if query and query not in f"{row.game_name}\n{row.text}".casefold():
                continue
            self.review_tree.insert(
                "",
                tk.END,
                iid=str(index),
                values=(row.game_name, row.appid),
            )
        children = self.review_tree.get_children()
        if children:
            self.review_tree.selection_set(children[0])
            self.review_tree.focus(children[0])
            self._show_selected_review()
        else:
            self._set_review_text("")

    def _review_tree_yview(self, *args: str) -> None:
        """Scroll the review list in response to its scrollbar."""
        _scroll_vertical(self.review_tree, *args)

    def _review_text_yview(self, *args: str) -> None:
        """Scroll the selected review text in response to its scrollbar."""
        _scroll_vertical(self.review_text, *args)

    def _achievement_tree_yview(self, *args: str) -> None:
        """Scroll the achievement table in response to its scrollbar."""
        _scroll_vertical(self.achievement_tree, *args)

    def _show_selected_review(self, _event: tk.Event | None = None) -> None:
        """Display the selected review, or clear the pane when none is selected."""
        selection = self.review_tree.selection()
        if not selection:
            self._set_review_text("")
            return
        row = self.review_rows[int(selection[0])]
        self._set_review_text(row.text)

    def _set_review_text(self, text: str) -> None:
        """Replace the contents of the read-only review pane."""
        self.review_text.configure(state=tk.NORMAL)
        self.review_text.delete("1.0", tk.END)
        self.review_text.insert("1.0", text)
        self.review_text.configure(state=tk.DISABLED)

    def _on_achievement_filter(self, *_args: str) -> None:
        """Refresh achievements after a search, status, or threshold change."""
        self._populate_achievements()

    def _on_status_selected(self, _event: tk.Event) -> None:
        """Refresh achievements when a status is selected."""
        self._populate_achievements()

    def _on_threshold_key(self, event: tk.Event) -> str:
        """Adjust the threshold with the up and down arrow keys."""
        self._adjust_threshold(1 if event.keysym == "Up" else -1)
        return "break"

    def _adjust_threshold(self, amount: int) -> None:
        """Adjust a valid threshold without leaving the supported range."""
        try:
            threshold = int(self.threshold.get())
        except ValueError:
            self._populate_achievements()
            return
        if not 1 <= threshold <= 99:
            self._populate_achievements()
            return
        self.threshold.set(str(min(99, max(1, threshold + amount))))

    def _sort_achievements(self, column: str) -> None:
        """Select a sort column or reverse its current direction."""
        if self._sort_column == column:
            self._sort_descending = not self._sort_descending
        else:
            self._sort_column = column
            self._sort_descending = column != "game"
        self._populate_achievements()

    def _populate_achievements(self) -> None:
        """Validate the threshold and rebuild the filtered achievement table."""
        try:
            threshold = int(self.threshold.get())
        except ValueError:
            self.achievement_summary.set("Enter a threshold from 1 to 99.")
            return
        if not 1 <= threshold <= 99:
            self.achievement_summary.set("Enter a threshold from 1 to 99.")
            return

        statuses = achievement_statuses(threshold)
        self.status_combobox.configure(values=list(statuses))
        if self.status_filter.get() not in statuses:
            self.status_filter.set("All")
        self._update_summary_cards(threshold)
        query = self.achievement_search.get().casefold().strip()
        selected_status = self.status_filter.get()
        filtered_rows = [
            row
            for row in self.achievement_rows
            if (not query or query in row.game_name.casefold())
            and (
                selected_status == "All"
                or achievement_status(row, threshold) == selected_status
                or (
                    selected_status == "Started"
                    and (progress := row.completion) is not None
                    and 0 < progress < threshold
                )
            )
        ]
        filtered_rows.sort(
            key=lambda row: self._achievement_sort_key(row, threshold),
            reverse=self._sort_descending,
        )

        for item in self.achievement_tree.get_children():
            self.achievement_tree.delete(item)
        for row in filtered_rows:
            status = achievement_status(row, threshold)
            progress = row.completion
            self.achievement_tree.insert(
                "",
                tk.END,
                iid=str(row.appid),
                values=(
                    row.game_name,
                    row.unlocked if row.unlocked is not None else "—",
                    row.total if row.total is not None else "—",
                    f"{progress:.1f}%" if progress is not None else "—",
                    f"{row.playtime_minutes / 60:.1f}",
                    status,
                ),
                tags=(
                    "Started"
                    if progress is not None and 0 < progress < threshold
                    else status,
                ),
            )
        self.achievement_summary.set(
            f"Showing {len(filtered_rows)} of {len(self.achievement_rows)} games "
            f"• near-complete threshold: {threshold}%"
        )

    def _achievement_sort_key(
        self, row: AchievementRow, threshold: int
    ) -> str | float | int:
        """Return the active sort value, using -1 for unavailable numbers."""
        if self._sort_column == "unlocked":
            return row.unlocked if row.unlocked is not None else -1
        if self._sort_column == "total":
            return row.total if row.total is not None else -1
        if self._sort_column == "progress":
            return row.completion if row.completion is not None else -1
        if self._sort_column == "playtime":
            return row.playtime_minutes
        if self._sort_column == "status":
            return achievement_status(row, threshold)
        return row.game_name.casefold()


def show_dashboard(
    reviews: dict[int, str],
    games: list[Game],
    achievements_map: dict[int, AchievementResult],
    review_game_names: Mapping[int, str] | None = None,
) -> None:
    """Open the desktop dashboard for collected or previously exported data."""
    try:
        root = tk.Tk()
    except tk.TclError as error:
        raise DashboardUnavailableError(
            f"Tkinter could not initialize a desktop window: {error}"
        ) from error
    InsightsDashboard(root, reviews, games, achievements_map, review_game_names)
    root.mainloop()
