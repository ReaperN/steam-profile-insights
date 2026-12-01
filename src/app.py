"""Application orchestration and the public compatibility facade."""

import argparse
import csv
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from tqdm import tqdm

from api import (
    calculate_retry_delay,
    fetch_achievements,
    fetch_games,
    fetch_review_game_names,
    is_retryable_achievement_error,
    parse_achievements_response,
    parse_games_response,
)
from config import (
    Config,
    ConfigurationError,
    Secret,
    config,
    configure_api_key,
)
from exports import load_outputs, save_outputs
from logging_utils import log
from models import AchievementResult, Game
from reviews import extract_reviews, extract_reviews_playwright

__all__ = [
    "AchievementResult",
    "Config",
    "ConfigurationError",
    "Secret",
    "calculate_retry_delay",
    "config",
    "configure_api_key",
    "extract_reviews",
    "extract_reviews_playwright",
    "fetch_achievements",
    "fetch_games",
    "is_retryable_achievement_error",
    "parse_achievements_response",
    "parse_games_response",
    "save_outputs",
]


def fetch_all_achievements(
    games: list[Game],
) -> dict[int, AchievementResult]:
    """Load achievements concurrently for every owned game."""
    results: dict[int, AchievementResult] = {}
    log("Starting parallel achievement loading...", source="fetch_all_achievements")
    with ThreadPoolExecutor(max_workers=config.MAX_WORKERS) as executor:
        futures = {
            executor.submit(fetch_achievements, game["appid"]): game["appid"]
            for game in games
        }
        for future in tqdm(
            as_completed(futures),
            total=len(futures),
            desc="Loading achievements",
            unit="game",
            file=sys.stdout,
        ):
            appid = futures[future]
            if future.cancelled():
                log(
                    f"Future for AppID {appid} was cancelled.",
                    source="fetch_all_achievements",
                )
                results[appid] = AchievementResult(None, None)
                continue
            exception = future.exception()
            if exception is not None:
                log(
                    f"Future failed for AppID {appid}: {exception}",
                    source="fetch_all_achievements",
                )
                results[appid] = AchievementResult(None, None)
                continue
            appid_ret, total, unlocked = future.result()
            results[appid_ret] = AchievementResult(total, unlocked)
    log(
        f"Achievement requests completed for {len(results)} games.",
        source="fetch_all_achievements",
    )
    return results


def main(argv: list[str] | None = None) -> None:
    """Run the requested configuration, offline dashboard, or export workflow."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--no-venv",
        action="store_true",
        help="skip virtual-environment bootstrapping in the source entry point",
    )
    parser.add_argument(
        "--configure-api-key",
        action="store_true",
        help="store the Steam API key in the operating-system keyring and exit",
    )
    parser.add_argument(
        "--no-gui",
        action="store_true",
        help="save CSV files and exit without opening the dashboard",
    )
    parser.add_argument(
        "--gui-only",
        action="store_true",
        help="open existing CSV exports without contacting Steam",
    )
    parser.add_argument(
        "--max-review-pages",
        type=int,
        default=argparse.SUPPRESS,
        help="maximum number of review pages to export (default: unlimited)",
    )
    args = parser.parse_args(argv)
    if args.gui_only and (
        args.no_gui or args.configure_api_key or hasattr(args, "max_review_pages")
    ):
        parser.error(
            "--gui-only cannot be combined with --no-gui, --configure-api-key "
            "or --max-review-pages"
        )
    max_review_pages: int | None = getattr(args, "max_review_pages", config.MAX_PAGES)
    if not args.gui_only and max_review_pages is not None and max_review_pages < 1:
        parser.error("--max-review-pages must be a positive integer")
    if args.gui_only:
        try:
            reviews, games, achievements_map, review_game_names = load_outputs()
        except (OSError, ValueError, UnicodeError, csv.Error) as error:
            parser.error(f"Cannot load CSV exports: {error}")
        print(
            f"Loaded {len(reviews)} reviews and {len(games)} games from existing CSVs."
        )
        for path in (config.REVIEWS_FILE, config.ACHIEVEMENTS_FILE):
            if not Path(path).exists():
                print(f"CSV export not found; corresponding data is empty: {path}")
        if not _open_dashboard(
            reviews, games, achievements_map, review_game_names, exports_saved=False
        ):
            raise SystemExit(1)
        return
    config.MAX_PAGES = max_review_pages
    if args.configure_api_key:
        configure_api_key()
        return
    try:
        config.validate()
        log("=== Start ===")
        print("Loading public Steam reviews...")
        reviews = extract_reviews()
        print(f"Reviews found: {len(reviews)}")
        print("Loading Steam game list...")
        games = fetch_games()
        missing_review_appids = reviews.keys() - {game["appid"] for game in games}
        review_game_names = fetch_review_game_names(missing_review_appids)
        if len(review_game_names) < len(missing_review_appids):
            print("Warning: Some review game titles could not be loaded; see the log.")
        print("Loading achievements in parallel...")
        ach_start = time.time()
        achievements_map = fetch_all_achievements(games)
        print(f"Achievement loading time: {round(time.time() - ach_start, 2)} seconds")
        print("Saving CSV files...")
        save_outputs(reviews, games, achievements_map, review_game_names)
        print("DONE!")
        print(config.REVIEWS_FILE)
        print(config.ACHIEVEMENTS_FILE)
        print(f"Log: {config.LOGFILE}")
        if not args.no_gui:
            _open_dashboard(reviews, games, achievements_map, review_game_names)
    except KeyboardInterrupt:
        log("Shutdown requested by user.", source="main", level="warning")
        print("\nShutdown requested. Resources were closed safely.")


def _open_dashboard(
    reviews: dict[int, str],
    games: list[Game],
    achievements_map: dict[int, AchievementResult],
    review_game_names: dict[int, str],
    *,
    exports_saved: bool = True,
) -> bool:
    """Open the dashboard and report whether it was available."""
    try:
        from dashboard import DashboardUnavailableError, show_dashboard
    except ModuleNotFoundError as error:
        if error.name not in {"tkinter", "_tkinter"}:
            raise
        message = "Tkinter is unavailable in this Python installation."
        log(message, source="dashboard", level="warning")
        prefix = (
            "CSV files were saved, but the dashboard" if exports_saved else "Dashboard"
        )
        print(f"{prefix} could not open: {message}")
        return False

    try:
        show_dashboard(reviews, games, achievements_map, review_game_names)
    except DashboardUnavailableError as error:
        log(error, source="dashboard", level="warning")
        prefix = (
            "CSV files were saved, but the dashboard" if exports_saved else "Dashboard"
        )
        print(f"{prefix} could not open: {error}")
        return False
    return True
