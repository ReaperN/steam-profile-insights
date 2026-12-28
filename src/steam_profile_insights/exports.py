"""CSV export helpers for reviews and achievement progress."""

import csv
import os
import sys
import tempfile
from collections.abc import Iterable, Mapping
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import TypeAlias

from .config import config
from .logging_utils import log
from .models import AchievementResult, Game, local_played_time

CsvValue: TypeAlias = str | int | float | None
CsvRow: TypeAlias = dict[str, CsvValue]

REVIEW_FIELDS = ["AppID", "Game Title", "Review"]
ACHIEVEMENT_FIELDS = [
    "AppID",
    "Game Title",
    "Playtime (h)",
    "Achievements Total",
    "Achievements Unlocked",
    "Completion %",
]
LAST_PLAYED_FIELD = "Last Played (Unix)"
LAST_PLAYED_SOURCE_FIELD = "Last Played Source"
GAME_LIST_SOURCE_FIELD = "Game List Source"
RELEASE_YEAR_FIELD = "Release Year"


def sanitize_csv_text(value: str) -> str:
    """Prevent spreadsheet formula execution for user-controlled text."""
    if value.startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


def _write_temporary_csv(
    destination: str,
    fieldnames: list[str],
    rows: Iterable[CsvRow],
) -> Path:
    """Write a complete CSV beside its destination without truncating it."""
    temporary_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            newline="",
            encoding="utf-8",
            dir=Path(destination).parent,
            prefix=f".{Path(destination).name}.",
            suffix=".tmp",
            delete=False,
        ) as temporary_file:
            temporary_path = Path(temporary_file.name)
            writer = csv.DictWriter(temporary_file, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(rows)
    except Exception:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)
        raise
    return temporary_path


def save_outputs(
    reviews: dict[int, str],
    games: list[Game],
    achievements_map: dict[int, AchievementResult],
    review_game_names: Mapping[int, str] | None = None,
) -> None:
    """Write review and achievement data to the configured CSV files."""
    game_names = dict(review_game_names or {})
    game_names.update({game["appid"]: game["name"] for game in games})
    review_rows: list[CsvRow] = [
        {
            "AppID": app_id,
            "Game Title": sanitize_csv_text(game_names.get(app_id, "")),
            "Review": sanitize_csv_text(text),
        }
        for app_id, text in reviews.items()
    ]
    achievement_rows: list[CsvRow] = []
    for game in games:
        appid = game["appid"]
        result = achievements_map.get(appid, AchievementResult(None, None))
        total, unlocked = result.total, result.unlocked
        completion = (
            round((unlocked / total) * 100, 2)
            if total is not None and unlocked is not None and total > 0
            else 0
            if total == 0 and unlocked == 0
            else None
        )
        achievement_rows.append(
            {
                "AppID": appid,
                "Game Title": sanitize_csv_text(game["name"]),
                "Playtime (h)": round(game["playtime_forever"] / 60, 2),
                "Achievements Total": total,
                "Achievements Unlocked": unlocked,
                "Completion %": completion,
                LAST_PLAYED_FIELD: game.get("rtime_last_played"),
                LAST_PLAYED_SOURCE_FIELD: "",
                GAME_LIST_SOURCE_FIELD: (
                    "Recently played" if game.get("recent_only") else ""
                ),
                RELEASE_YEAR_FIELD: game.get("release_year"),
            }
        )

    temporary_paths: list[Path] = []
    try:
        # Stage both CSVs before replacing either existing export.
        temporary_paths.append(
            _write_temporary_csv(config.REVIEWS_FILE, REVIEW_FIELDS, review_rows)
        )
        temporary_paths.append(
            _write_temporary_csv(
                config.ACHIEVEMENTS_FILE,
                [
                    *ACHIEVEMENT_FIELDS,
                    LAST_PLAYED_FIELD,
                    LAST_PLAYED_SOURCE_FIELD,
                    GAME_LIST_SOURCE_FIELD,
                    RELEASE_YEAR_FIELD,
                ],
                achievement_rows,
            )
        )
        os.replace(temporary_paths[0], config.REVIEWS_FILE)
        os.replace(temporary_paths[1], config.ACHIEVEMENTS_FILE)
    finally:
        for temporary_path in temporary_paths:
            temporary_path.unlink(missing_ok=True)

    log(
        f"Outputs saved: {config.REVIEWS_FILE}, {config.ACHIEVEMENTS_FILE}",
        source="save_outputs",
    )


def _read_export(path: Path, fields: list[str]) -> list[dict[str, str]]:
    """Read an export and reject malformed rows or missing columns."""
    previous_limit = csv.field_size_limit()
    try:
        csv.field_size_limit(2**31 - 1)
        with path.open(newline="", encoding="utf-8-sig") as file:
            reader = csv.reader(file, strict=True)
            headers = next(reader, None)
            if headers is None or len(headers) != len(set(headers)):
                raise ValueError(f"{path}: missing or duplicate CSV headers")
            if not set(fields).issubset(headers):
                raise ValueError(f"{path}: missing required CSV columns")
            rows: list[dict[str, str]] = []
            for values in reader:
                if len(values) != len(headers):
                    raise ValueError(f"{path}:{reader.line_num}: invalid column count")
                rows.append(dict(zip(headers, values, strict=True)))
            return rows
    finally:
        csv.field_size_limit(previous_limit)


def load_outputs() -> tuple[
    dict[int, str], list[Game], dict[int, AchievementResult], dict[int, str]
]:
    """Load whichever configured CSV exports exist for an offline dashboard."""
    reviews_path = Path(config.REVIEWS_FILE)
    achievements_path = Path(config.ACHIEVEMENTS_FILE)
    has_reviews = reviews_path.exists()
    has_achievements = achievements_path.exists()
    if not has_reviews and not has_achievements:
        raise FileNotFoundError(
            "No CSV exports found. Run the application without --gui-only first."
        )

    reviews: dict[int, str] = {}
    games: list[Game] = []
    achievements: dict[int, AchievementResult] = {}
    review_names: dict[int, str] = {}

    if has_reviews:
        for row in _read_export(reviews_path, REVIEW_FIELDS):
            try:
                appid = int(row["AppID"])
                if appid <= 0 or appid in reviews:
                    raise ValueError("invalid or duplicate AppID")
            except ValueError as error:
                raise ValueError(
                    f"{reviews_path}: invalid or duplicate AppID"
                ) from error
            reviews[appid] = row["Review"]
            if row["Game Title"]:
                review_names[appid] = row["Game Title"]

    if has_achievements:
        for row in _read_export(achievements_path, ACHIEVEMENT_FIELDS):
            try:
                appid = int(row["AppID"])
                hours = Decimal(row["Playtime (h)"])
                if (
                    not hours.is_finite()
                    or hours < 0
                    or hours > Decimal(sys.maxsize // 60)
                ):
                    raise ValueError("invalid playtime")
                minutes = round(hours * 60)
                total = (
                    int(row["Achievements Total"])
                    if row["Achievements Total"]
                    else None
                )
                unlocked = (
                    int(row["Achievements Unlocked"])
                    if row["Achievements Unlocked"]
                    else None
                )
                if (
                    appid <= 0
                    or appid in achievements
                    or (total is None) != (unlocked is None)
                    or (total is not None and total < 0)
                    or (unlocked is not None and unlocked < 0)
                    or (total is not None and unlocked is not None and unlocked > total)
                ):
                    raise ValueError("invalid achievement data")
            except (ValueError, InvalidOperation) as error:
                raise ValueError(
                    f"{achievements_path}: invalid or duplicate achievement data"
                ) from error
            game: Game = {
                "appid": appid,
                "name": row["Game Title"],
                "playtime_forever": minutes,
            }
            raw_last_played = row.get(LAST_PLAYED_FIELD, "")
            try:
                last_played = int(raw_last_played)
            except ValueError:
                last_played = 0
            source = row.get(LAST_PLAYED_SOURCE_FIELD, "")
            if local_played_time(last_played) is not None and source == "":
                game["rtime_last_played"] = last_played
            list_source = row.get(GAME_LIST_SOURCE_FIELD, "")
            if list_source == "Recently played":
                game["recent_only"] = True
            elif list_source:
                raise ValueError(f"{achievements_path}: invalid game list source")
            raw_year = row.get(RELEASE_YEAR_FIELD, "")
            if raw_year:
                try:
                    year = int(raw_year)
                except ValueError:
                    year = 0
                if 1900 <= year <= 2099:
                    game["release_year"] = year
            games.append(game)
            achievements[appid] = AchievementResult(total, unlocked)

    return reviews, games, achievements, review_names
