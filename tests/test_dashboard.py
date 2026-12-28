"""Tests for dashboard progress classification and scrollbars."""

import ctypes
import sys
import tkinter as tk
from collections.abc import Callable, Mapping
from ctypes import wintypes
from datetime import datetime, timezone
from pathlib import Path
from tkinter import ttk
from typing import Any
from unittest.mock import Mock

import pytest
from _pytest.monkeypatch import MonkeyPatch

from steam_profile_insights import app, dashboard
from steam_profile_insights.dashboard import (
    AchievementRow,
    InsightsDashboard,
    achievement_status,
    achievement_statuses,
)
from steam_profile_insights.models import AchievementResult, Game


def test_native_title_bar_leaves_other_platforms_unchanged(
    monkeypatch: MonkeyPatch,
) -> None:
    """Do not apply Windows-specific styling on other operating systems."""
    root = Mock(spec=tk.Tk)
    monkeypatch.setattr(dashboard.sys, "platform", "linux")

    dashboard.configure_windows_title_bar(root)

    root.update_idletasks.assert_not_called()


@pytest.mark.parametrize("background_fails", [False, True])
def test_windows_title_bar_colors_and_fallback(
    monkeypatch: MonkeyPatch, background_fails: bool
) -> None:
    """Apply matching colors and restore the default text if the background fails."""
    root = Mock(spec=tk.Tk)
    root.winfo_id.return_value = 123
    user32 = Mock()
    user32.GetParent.return_value = 456
    dwm = Mock()
    calls: list[tuple[int, int]] = []

    def set_attribute(hwnd: int, attribute: int, value: Any, size: int) -> int:
        """Record the native attribute value and simulate a background failure."""
        assert hwnd == 456
        assert size == ctypes.sizeof(wintypes.DWORD)
        calls.append(
            (
                attribute,
                ctypes.cast(value, ctypes.POINTER(wintypes.DWORD)).contents.value,
            )
        )
        return -1 if background_fails and attribute == 35 else 0

    dwm.DwmSetWindowAttribute.side_effect = set_attribute
    loader = Mock(side_effect=[user32, dwm])
    logger = Mock()
    monkeypatch.setattr(dashboard.sys, "platform", "win32")
    monkeypatch.setattr(dashboard.ctypes, "WinDLL", loader, raising=False)
    monkeypatch.setattr(dashboard, "log", logger)

    dashboard.configure_windows_title_bar(root)

    assert calls[:3] == [(20, 1), (36, 0xF4EDE8), (35, 0x1B1511)]
    if background_fails:
        assert calls[3:] == [(36, 0xFFFFFFFF)]
        logger.assert_called_once()
    else:
        assert len(calls) == 3
        logger.assert_not_called()


@pytest.mark.parametrize(
    ("total", "unlocked", "threshold", "expected"),
    [
        (None, None, 80, "Unavailable"),
        (0, 0, 80, "No achievements"),
        (10, 0, 80, "Not started"),
        (10, 3, 80, "Gaining ground (30-<35%)"),
        (10, 8, 80, "Nearly complete"),
        (10, 9, 90, "Nearly complete"),
        (10, 10, 80, "Completed"),
    ],
)
def test_achievement_status_uses_threshold(
    total: int | None,
    unlocked: int | None,
    threshold: int,
    expected: str,
) -> None:
    """Classify unavailable, started, nearly complete, and completed games."""
    row = AchievementRow(
        appid=10,
        game_name="Example",
        total=total,
        unlocked=unlocked,
        playtime_minutes=0,
    )

    assert achievement_status(row, threshold) == expected


@pytest.mark.parametrize(
    ("unlocked", "threshold", "expected"),
    [
        (1, 90, "First steps (>0-<5%)"),
        (49, 90, "First steps (>0-<5%)"),
        (50, 90, "Getting started (5-<10%)"),
        (529, 53, "Halfway there (50-<53%)"),
        (530, 53, "Nearly complete"),
        (799, 80, "Three quarters done (75-<80%)"),
        (800, 80, "Nearly complete"),
        (899, 90, "Almost there (85-<90%)"),
        (900, 90, "Nearly complete"),
        (949, 95, "Finish in sight (90-<95%)"),
        (950, 95, "Nearly complete"),
        (9, 1, "First steps (>0-<1%)"),
        (10, 1, "Nearly complete"),
        (989, 99, "Final stretch (95-<99%)"),
        (990, 99, "Nearly complete"),
    ],
)
def test_achievement_status_respects_exact_boundaries(
    unlocked: int, threshold: int, expected: str
) -> None:
    """Check progress intervals and near-completion thresholds at their edges."""
    row = AchievementRow(1, "Example", 1000, unlocked, 0)
    assert achievement_status(row, threshold) == expected


def test_five_percent_statuses_are_distinct_and_filterable() -> None:
    """Each five-percent interval has a distinct selectable status."""
    statuses = [
        achievement_status(AchievementRow(1, "Example", 100, percent, 0), 99)
        for percent in [1, *range(5, 100, 5)]
    ]
    assert len(set(statuses)) == 20
    assert all(status in achievement_statuses(99) for status in statuses)


def test_completion_is_clamped_to_full_progress() -> None:
    """More unlocked achievements than the total cannot exceed 100 percent."""
    row = AchievementRow(
        appid=10,
        game_name="Example",
        total=10,
        unlocked=12,
        playtime_minutes=0,
    )

    assert row.completion == 100


def test_last_played_tab_sorts_and_displays_recent_only_games() -> None:
    try:
        root = tk.Tk()
    except tk.TclError as error:
        pytest.skip(f"Tk display unavailable: {error}")
    try:
        games: list[Game] = [
            {"appid": 1, "name": "Missing", "playtime_forever": 0},
            {
                "appid": 2,
                "name": "API",
                "playtime_forever": 60,
                "rtime_last_played": 1700000000,
                "release_year": 2010,
            },
            {
                "appid": 3,
                "name": "Recent",
                "playtime_forever": 300,
                "recent_only": True,
                "release_year": 2022,
            },
            {
                "appid": 4,
                "name": "Earlier",
                "playtime_forever": 10,
                "rtime_last_played": 1600000000,
                "release_year": 2018,
            },
        ]
        instance = InsightsDashboard(root, {}, games, {})
        tree = instance.played_tree
        root.geometry("900x620")
        instance.tabs.tk.call(instance.tabs, "select", 2)
        root.update()
        controls = next(
            child
            for child in tree.master.winfo_children()
            if isinstance(child, tk.Frame)
        )
        assert all(
            child.winfo_rootx() + child.winfo_width()
            <= controls.winfo_rootx() + controls.winfo_width()
            for child in controls.winfo_children()
        )
        assert tree.get_children() == ("2", "4", "1", "3")
        expected = datetime.fromtimestamp(1700000000, tz=timezone.utc).astimezone()
        assert tree.item("2", "values")[2] == expected.strftime("%Y-%m-%d %H:%M:%S %z")
        assert tree.item("3", "values")[2] == "Nicht verfügbar (kürzlich)"
        assert tree.item("1", "values")[2] == "Nicht verfügbar"
        assert len(instance.achievement_rows) == 3
        assert "2 von 3 Spielen gespielt" in instance.played_summary.get()
        tree.tk.call(tree.heading("last_played", "command"))
        assert tree.get_children() == ("4", "2", "1", "3")
        tree.tk.call(tree.heading("game", "command"))
        assert tree.get_children() == ("2", "4", "1", "3")
        instance.played_search.set("api 2010")
        assert tree.get_children() == ("2",)
        instance.played_search.set("")
        instance.played_year_filter.set(str(expected.year))
        instance.release_year_filter.set("2010")
        assert tree.get_children() == ("2",)
        instance.release_year_filter.set("Nicht verfügbar")
        assert tree.get_children() == ()
    finally:
        root.destroy()


def test_last_played_sorting_without_display() -> None:
    instance = InsightsDashboard.__new__(InsightsDashboard)
    games: list[Game] = [
        {"appid": 1, "name": "Missing", "playtime_forever": 0},
        {
            "appid": 2,
            "name": "API",
            "playtime_forever": 60,
            "rtime_last_played": 1700000000,
            "release_year": 2010,
        },
        {
            "appid": 3,
            "name": "Recent",
            "playtime_forever": 300,
            "recent_only": True,
            "release_year": 2022,
        },
        {
            "appid": 4,
            "name": "Earlier",
            "playtime_forever": 10,
            "rtime_last_played": 1600000000,
            "release_year": 2018,
        },
    ]
    instance.played_games = games
    search = Mock(spec=tk.StringVar)
    search.get.return_value = ""
    played_filter = Mock(spec=tk.StringVar)
    played_filter.get.return_value = "Alle"
    release_filter = Mock(spec=tk.StringVar)
    release_filter.get.return_value = "Alle"
    summary = Mock(spec=tk.StringVar)
    instance.played_search = search
    instance.played_year_filter = played_filter
    instance.release_year_filter = release_filter
    instance.played_summary = summary
    instance._played_sort_column = "last_played"  # pyright: ignore[reportPrivateUsage]
    instance._played_sort_descending = True  # pyright: ignore[reportPrivateUsage]
    tree = Mock(spec=ttk.Treeview)
    tree.get_children.return_value = ()
    instance.played_tree = tree
    instance._populate_played()  # pyright: ignore[reportPrivateUsage]
    calls = tree.insert.call_args_list
    assert [call.kwargs["iid"] for call in calls] == ["2", "4", "1", "3"]
    expected = datetime.fromtimestamp(1700000000, tz=timezone.utc).astimezone()
    assert calls[0].kwargs["values"][2] == expected.strftime("%Y-%m-%d %H:%M:%S %z")
    assert calls[2].kwargs["values"][2] == "Nicht verfügbar"
    assert calls[3].kwargs["values"][2] == "Nicht verfügbar (kürzlich)"
    assert "2 von 3 Spielen gespielt" in summary.set.call_args.args[0]
    tree.insert.reset_mock()
    instance._sort_played("last_played")  # pyright: ignore[reportPrivateUsage]
    assert [call.kwargs["iid"] for call in tree.insert.call_args_list] == [
        "4",
        "2",
        "1",
        "3",
    ]
    tree.insert.reset_mock()
    search.get.return_value = "api 2010"
    instance._populate_played()  # pyright: ignore[reportPrivateUsage]
    assert [call.kwargs["iid"] for call in tree.insert.call_args_list] == ["2"]
    tree.insert.reset_mock()
    search.get.return_value = ""
    played_filter.get.return_value = str(expected.year)
    release_filter.get.return_value = "2018"
    instance._populate_played()  # pyright: ignore[reportPrivateUsage]
    assert not tree.insert.called
    release_filter.get.return_value = "2010"
    instance._populate_played()  # pyright: ignore[reportPrivateUsage]
    assert [call.kwargs["iid"] for call in tree.insert.call_args_list] == ["2"]
    tree.insert.reset_mock()
    played_filter.get.return_value = "Nicht verfügbar"
    release_filter.get.return_value = "2022"
    instance._populate_played()  # pyright: ignore[reportPrivateUsage]
    assert [call.kwargs["iid"] for call in tree.insert.call_args_list] == ["3"]
    tree.insert.reset_mock()
    played_filter.get.return_value = "Alle"
    release_filter.get.return_value = "Alle"
    search.get.return_value = str(expected.year)
    instance._populate_played()  # pyright: ignore[reportPrivateUsage]
    assert [call.kwargs["iid"] for call in tree.insert.call_args_list] == ["2"]
    tree.insert.reset_mock()
    search.get.return_value = ""
    instance._sort_played("release_year")  # pyright: ignore[reportPrivateUsage]
    assert [call.kwargs["iid"] for call in tree.insert.call_args_list] == [
        "3",
        "4",
        "2",
        "1",
    ]


@pytest.mark.parametrize(("key", "amount"), [("Up", 1), ("Down", -1)])
def test_threshold_arrow_keys_adjust_value(key: str, amount: int) -> None:
    """Keep arrow-key adjustment available alongside the new buttons."""
    instance = Mock(spec=InsightsDashboard)
    event = Mock(spec=tk.Event)
    event.keysym = key

    result = InsightsDashboard._on_threshold_key(  # pyright: ignore[reportPrivateUsage]
        instance, event
    )

    assert result == "break"
    instance._adjust_threshold.assert_called_once_with(amount)


def test_show_dashboard_starts_tkinter(monkeypatch: MonkeyPatch) -> None:
    """Run the actual dashboard entry point through its native event loop."""
    original_mainloop: Callable[[tk.Tk], None] = tk.Tk.mainloop
    opened: list[tk.Tk] = []

    def close_after_start(root: tk.Tk) -> None:
        """Run the real event loop briefly and close the test window."""
        opened.append(root)
        root.after(100, root.quit)
        try:
            original_mainloop(root)
        finally:
            root.destroy()

    monkeypatch.setattr(tk.Tk, "mainloop", close_after_start)
    try:
        dashboard.show_dashboard({}, [], {})
    except dashboard.DashboardUnavailableError as error:
        pytest.skip(f"Tk display unavailable: {error}")
    assert len(opened) == 1


def test_gui_only_opens_exported_data_in_dashboard(
    tmp_path: Path, monkeypatch: MonkeyPatch
) -> None:
    """Run the offline entry point with real CSVs and a real dashboard window."""
    try:
        probe = tk.Tk()
    except tk.TclError as error:
        pytest.skip(f"Tk display unavailable: {error}")
    monkeypatch.setattr(app.config, "REVIEWS_FILE", str(tmp_path / "reviews.csv"))
    monkeypatch.setattr(app.config, "ACHIEVEMENTS_FILE", str(tmp_path / "games.csv"))
    monkeypatch.setattr(app.config, "MAX_PAGES", None)
    app.save_outputs(
        {10: "A saved review"},
        [{"appid": 10, "name": "Saved game", "playtime_forever": 60}],
        {10: AchievementResult(10, 5)},
    )
    original_init = InsightsDashboard.__init__
    original_mainloop: Callable[[tk.Tk], None] = tk.Tk.mainloop
    windows: list[InsightsDashboard] = []

    def capture_dashboard(
        self: InsightsDashboard,
        root: tk.Tk,
        reviews: dict[int, str],
        games: list[Game],
        achievements_map: dict[int, AchievementResult],
        review_game_names: Mapping[int, str] | None = None,
    ) -> None:
        """Capture the real dashboard instance after it has been built."""
        original_init(self, root, reviews, games, achievements_map, review_game_names)
        windows.append(self)

    def close_after_start(root: tk.Tk) -> None:
        """Run the real event loop briefly and close the test window."""
        root.after(100, root.quit)
        original_mainloop(root)

    monkeypatch.setattr(InsightsDashboard, "__init__", capture_dashboard)
    monkeypatch.setattr(tk.Tk, "mainloop", close_after_start)
    monkeypatch.setattr(dashboard.tk, "Tk", lambda: probe)
    try:
        app.main(["--gui-only"])
    finally:
        probe.destroy()
    assert len(windows) == 1
    assert windows[0].review_rows[0].text == "A saved review"
    assert windows[0].achievement_rows[0].game_name == "Saved game"
    assert windows[0].achievement_rows[0].completion == 50


def test_achievement_filter_tracks_threshold_changes(monkeypatch: MonkeyPatch) -> None:
    """Check native styling and threshold-driven status choices and summary."""
    try:
        root = tk.Tk()
    except tk.TclError as error:
        pytest.skip(f"Tk display unavailable: {error}")

    try:
        games: list[Game] = [
            {"appid": percent, "name": f"Game {percent}", "playtime_forever": 0}
            for percent in (45, 50, 90, 100)
        ]
        achievements = {
            percent: AchievementResult(100, percent) for percent in (45, 50, 90, 100)
        }
        logger = Mock()
        monkeypatch.setattr("steam_profile_insights.dashboard.log", logger)
        dashboard = InsightsDashboard(root, {}, games, achievements)
        if sys.platform == "win32" and sys.getwindowsversion().build >= 22000:
            logger.assert_not_called()
        root.geometry("900x620")
        dashboard.tabs.tk.call(dashboard.tabs, "select", 1)
        root.update()
        controls = dashboard.status_combobox.master
        decrement = next(
            child
            for child in controls.winfo_children()
            if isinstance(child, tk.Button) and child.cget("text") == "-"
        )
        increment = next(
            child
            for child in controls.winfo_children()
            if isinstance(child, tk.Button) and child.cget("text") == "+"
        )
        percent_label = next(
            child
            for child in controls.winfo_children()
            if isinstance(child, tk.Label) and child.cget("text") == "%"
        )
        assert percent_label.winfo_rootx() + percent_label.winfo_width() <= (
            root.winfo_rootx() + root.winfo_width()
        )
        hover_color = ttk.Style(root).lookup(
            "Treeview.Heading", "background", ("active",)
        )
        assert max(root.winfo_rgb(hover_color)) < 32768
        assert dashboard.threshold.get() == "90"
        assert dashboard.metric_values["nearly"].cget("text") == "1"
        total_width = sum(
            int(dashboard.achievement_tree.column(column, "width"))
            for column in (
                "game",
                "unlocked",
                "total",
                "progress",
                "playtime",
                "status",
            )
        )
        assert total_width <= dashboard.achievement_tree.winfo_width()

        dashboard.status_combobox.set("Started")
        dashboard.status_combobox.event_generate("<<ComboboxSelected>>")
        root.update()
        assert set(dashboard.achievement_tree.get_children()) == {"45", "50"}

        dashboard.status_combobox.set("Almost halfway (45-<50%)")
        dashboard.status_combobox.event_generate("<<ComboboxSelected>>")
        root.update()
        assert dashboard.achievement_tree.get_children() == ("45",)

        dashboard.threshold.set("47")
        root.update()
        assert dashboard.status_filter.get() == "All"
        assert "Almost halfway (45-<47%)" in dashboard.status_combobox.cget("values")
        assert dashboard.metric_values["nearly"].cget("text") == "2"
        assert len(dashboard.achievement_tree.get_children()) == 4
        sort_command = dashboard.achievement_tree.heading("game", "command")
        dashboard.achievement_tree.tk.call(sort_command)
        assert dashboard.achievement_tree.get_children() == ("100", "45", "50", "90")
        dashboard.achievement_tree.tk.call(sort_command)
        assert dashboard.achievement_tree.get_children() == ("90", "50", "45", "100")

        increment.invoke()
        assert dashboard.threshold.get() == "48"
        decrement.invoke()
        assert dashboard.threshold.get() == "47"
        dashboard.threshold.set("99")
        increment.invoke()
        assert dashboard.threshold.get() == "99"
        dashboard.threshold.set("1")
        decrement.invoke()
        assert dashboard.threshold.get() == "1"
        dashboard.threshold.set("invalid")
        increment.invoke()
        assert dashboard.threshold.get() == "invalid"
        assert dashboard.achievement_summary.get() == "Enter a threshold from 1 to 99."
    finally:
        root.destroy()


def test_scrollbars_follow_content_and_filtering() -> None:
    """Scrollbars appear only when the current content exceeds the viewport."""
    try:
        root = tk.Tk()
    except tk.TclError as error:
        pytest.skip(f"Tk display unavailable: {error}")

    try:
        games: list[Game] = [
            {"appid": index, "name": f"Game {index}", "playtime_forever": 0}
            for index in range(40)
        ]
        reviews = {
            index: "Short review" if index == 39 else "Long review\n" * 100
            for index in range(40)
        }
        reviews[100] = "Review for a game missing from the owned list"
        achievements = {index: AchievementResult(10, 5) for index in range(40)}
        dashboard = InsightsDashboard(
            root, reviews, games, achievements, {100: "Resolved game"}
        )
        root.update()
        assert dashboard.review_rows[-1].game_name == "Resolved game"

        def scrollbar_for(widget: tk.Widget) -> ttk.Scrollbar:
            """Find the scrollbar sharing a container with the given widget."""
            return next(
                child
                for child in widget.master.winfo_children()
                if isinstance(child, ttk.Scrollbar)
            )

        review_scroll = scrollbar_for(dashboard.review_tree)
        text_scroll = scrollbar_for(dashboard.review_text)
        achievement_scroll = scrollbar_for(dashboard.achievement_tree)
        assert review_scroll.winfo_ismapped()
        assert text_scroll.winfo_ismapped()
        dashboard.review_tree.yview_moveto(1)
        root.update()
        assert review_scroll.winfo_ismapped()

        dashboard.review_search.set("Game 39")
        root.update()
        assert not review_scroll.winfo_ismapped()
        assert not text_scroll.winfo_ismapped()

        dashboard.review_search.set("Game 1")
        root.geometry("1180x620")
        root.update()
        assert review_scroll.winfo_ismapped()
        root.geometry("1180x1000")
        root.update()
        assert not review_scroll.winfo_ismapped()

        root.geometry("1180x800")
        dashboard.review_search.set("")
        root.update()
        assert review_scroll.winfo_ismapped()
        assert text_scroll.winfo_ismapped()

        dashboard.tabs.tk.call(dashboard.tabs, "select", 1)
        root.update()
        assert achievement_scroll.winfo_ismapped()
        dashboard.achievement_search.set("Game 39")
        root.update()
        assert not achievement_scroll.winfo_ismapped()
        dashboard.achievement_search.set("")
        root.update()
        assert achievement_scroll.winfo_ismapped()
    finally:
        root.destroy()
