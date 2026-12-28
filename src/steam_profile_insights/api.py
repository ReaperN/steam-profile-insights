"""Steam Web API access, response validation, and retry handling."""

import datetime
import email.utils
import json
import random
import re
import threading
import time
from collections.abc import Iterable, Mapping
from typing import Any, Literal, cast

from requests import Session
from requests import exceptions as req_exceptions
from tenacity import retry, retry_if_exception, stop_after_attempt

from .config import config
from .http_utils import HttpResponseError, get_limited_response
from .logging_utils import log
from .models import Game, local_played_time

MAX_RETRY_ATTEMPTS = 3
STORE_BATCH_SIZE = 100
STORE_FALLBACK_LIMIT = 30
STORE_FALLBACK_DELAY = 0.5
STORE_TITLE_LOOKUP_LIMIT = 30
STORE_TITLE_LOOKUP_DELAY = 0.5
thread_local = threading.local()
SchemaCandidate = Literal["missing_list", "no_stats"]


def get_session() -> Session:
    """Return the HTTP session local to the current worker thread."""
    if not hasattr(thread_local, "session"):
        thread_local.session = Session()
    return thread_local.session


def is_retryable_achievement_error(error: BaseException) -> bool:
    """Return whether an achievement request should be retried."""
    if isinstance(error, (HttpResponseError, req_exceptions.TooManyRedirects)):
        return False
    if isinstance(error, req_exceptions.HTTPError):
        status_code = error.response.status_code if error.response is not None else None
        return status_code == 429 or (
            status_code is not None and 500 <= status_code < 600
        )
    return isinstance(error, (req_exceptions.RequestException, ValueError))


def calculate_retry_delay(
    delay: float, maximum: float, preserve_delay: bool = False
) -> float:
    """Calculate a bounded retry delay with random jitter."""
    delay = max(delay, 0)
    if preserve_delay:
        base_delay = min(delay, maximum)
        jitter_limit = min(base_delay, maximum - base_delay)
        return base_delay + random.uniform(0, jitter_limit)
    return random.uniform(0, min(delay, maximum))


def wait_for_achievement_retry(retry_state: Any) -> float:
    """Calculate retry timing from the exception stored in a Tenacity state."""
    error = retry_state.outcome.exception()
    if isinstance(error, req_exceptions.HTTPError):
        response = error.response
        if response is not None and response.status_code == 429:
            retry_after = response.headers.get("Retry-After")
            if retry_after:
                try:
                    return calculate_retry_delay(
                        float(retry_after), 60, preserve_delay=True
                    )
                except ValueError:
                    try:
                        retry_at = email.utils.parsedate_to_datetime(retry_after)
                        if retry_at.tzinfo is None:
                            retry_at = retry_at.replace(tzinfo=datetime.timezone.utc)
                        delay = (
                            retry_at - datetime.datetime.now(datetime.timezone.utc)
                        ).total_seconds()
                        return calculate_retry_delay(delay, 60, preserve_delay=True)
                    except (TypeError, ValueError, OverflowError):
                        pass
    # Invalid or absent Retry-After headers fall back to exponential backoff.
    return calculate_retry_delay(2 ** max(retry_state.attempt_number - 1, 0), 30)


def parse_games_response(data: object) -> list[Game]:
    """Validate and normalize the owned-games response from Steam."""
    if not isinstance(data, Mapping):
        raise ValueError("Steam game response must be a JSON object")
    data = cast(Mapping[str, Any], data)
    response = data.get("response")
    if not isinstance(response, Mapping):
        raise ValueError("Steam game response is missing an object at 'response'")
    response = cast(Mapping[str, Any], response)
    raw_games = response.get("games")
    if not isinstance(raw_games, list):
        raise ValueError("Steam game response is missing a list at 'response.games'")
    raw_games = cast(list[Any], raw_games)
    games: list[Game] = []
    for index, raw_game in enumerate(raw_games):
        if not isinstance(raw_game, Mapping):
            raise ValueError(f"Steam game at index {index} must be a JSON object")
        raw_game = cast(Mapping[str, Any], raw_game)
        appid = raw_game.get("appid")
        name = raw_game.get("name")
        playtime = raw_game.get("playtime_forever")
        if (
            isinstance(appid, bool)
            or not isinstance(appid, int)
            or appid <= 0
            or not isinstance(name, str)
            or not name.strip()
            or isinstance(playtime, bool)
            or not isinstance(playtime, int)
            or playtime < 0
        ):
            raise ValueError(
                f"Steam game at index {index} has invalid appid, name, or playtime"
            )
        game: Game = {"appid": appid, "name": name, "playtime_forever": playtime}
        last_played = raw_game.get("rtime_last_played")
        if isinstance(last_played, int) and local_played_time(last_played) is not None:
            game["rtime_last_played"] = last_played
        games.append(game)
    return games


def parse_achievements_response(data: object) -> list[Mapping[str, Any]]:
    """Validate and return achievement records from a Steam response."""
    if not isinstance(data, Mapping):
        raise ValueError("Steam achievement response must be a JSON object")
    data = cast(Mapping[str, Any], data)
    playerstats = data.get("playerstats")
    if not isinstance(playerstats, Mapping):
        raise ValueError(
            "Steam achievement response is missing an object at 'playerstats'"
        )
    playerstats = cast(Mapping[str, Any], playerstats)
    raw_achievements = playerstats.get("achievements")
    if not isinstance(raw_achievements, list):
        raise ValueError(
            "Steam achievement response is missing a list at 'playerstats.achievements'"
        )
    raw_achievements = cast(list[Any], raw_achievements)
    achievements: list[Mapping[str, Any]] = []
    for index, achievement in enumerate(raw_achievements):
        if not isinstance(achievement, Mapping):
            raise ValueError(
                f"Steam achievement at index {index} must be a JSON object"
            )
        achievement = cast(Mapping[str, Any], achievement)
        achieved = achievement.get("achieved")
        if (
            isinstance(achieved, bool)
            or not isinstance(achieved, int)
            or achieved not in {0, 1}
        ):
            raise ValueError(
                f"Steam achievement at index {index} has an invalid 'achieved' value"
            )
        achievements.append(achievement)
    return achievements


def _schema_candidate(data: object, status_code: int) -> SchemaCandidate | None:
    """Identify the observed player-response shapes that warrant a schema check."""
    if not isinstance(data, Mapping):
        return None
    data = cast(Mapping[str, object], data)
    stats = data.get("playerstats")
    if not isinstance(stats, Mapping) or "error" in data:
        return None
    stats = cast(Mapping[str, object], stats)
    if "achievements" in stats:
        return None
    if status_code == 200 and stats.get("success") is True and "error" not in stats:
        return "missing_list"
    if (
        status_code == 400
        and stats.get("success") is False
        and stats.get("error") == "Requested app has no stats"
    ):
        return "no_stats"
    return None


@retry(
    wait=wait_for_achievement_retry,
    stop=stop_after_attempt(MAX_RETRY_ATTEMPTS + 1),
    retry=retry_if_exception(is_retryable_achievement_error),
    reraise=True,
)
def _schema_confirms_no_achievements(appid: int, candidate: SchemaCandidate) -> bool:
    """Confirm an observed no-achievement response using the game's schema."""
    response, response_text = get_limited_response(
        get_session(),
        "https://api.steampowered.com/ISteamUserStats/GetSchemaForGame/v2/",
        params={"key": config.API_KEY.get(), "appid": appid},
        headers={},
        timeout=10,
        allowed_hosts=frozenset({"api.steampowered.com"}),
    )
    response.raise_for_status()
    if response.status_code != 200:
        raise ValueError(f"Steam schema response for {appid} has unexpected status")
    data: object = json.loads(response_text)
    if not isinstance(data, Mapping):
        raise ValueError(f"Steam schema response for {appid} must be a JSON object")
    data = cast(Mapping[str, object], data)
    game = data.get("game")
    if "error" in data or not isinstance(game, Mapping):
        raise ValueError(f"Steam schema response for {appid} has invalid game data")
    game = cast(Mapping[str, object], game)
    if "error" in game or game.get("success") is False:
        raise ValueError(f"Steam schema response for {appid} reports an error")
    if "availableGameStats" not in game:
        return candidate == "no_stats" and not game
    stats = game["availableGameStats"]
    if not isinstance(stats, Mapping):
        raise ValueError(f"Steam schema response for {appid} has invalid stats")
    stats = cast(Mapping[str, object], stats)
    if "error" in stats:
        raise ValueError(f"Steam schema response for {appid} reports a stats error")
    if "achievements" in stats:
        definitions = stats["achievements"]
        if not isinstance(definitions, list):
            raise ValueError(
                f"Steam schema response for {appid} has invalid achievements"
            )
        return not definitions
    name = game.get("gameName")
    version = game.get("gameVersion")
    # Steam can return an empty game name for a valid schema.
    if not isinstance(name, str) or not isinstance(version, str) or not version.strip():
        return False
    if not stats:
        return True
    stat_definitions = stats.get("stats")
    if not isinstance(stat_definitions, list):
        return False
    stat_definitions = cast(list[object], stat_definitions)

    def valid_stat(item: object) -> bool:
        if not isinstance(item, Mapping):
            return False
        stat = cast(Mapping[str, object], item)
        stat_name = stat.get("name")
        return isinstance(stat_name, str) and bool(stat_name.strip())

    return bool(stat_definitions) and all(valid_stat(item) for item in stat_definitions)


@retry(
    wait=wait_for_achievement_retry,
    stop=stop_after_attempt(MAX_RETRY_ATTEMPTS + 1),
    retry=retry_if_exception(is_retryable_achievement_error),
    reraise=True,
)
def _fetch_achievements_with_retry(
    appid: int,
) -> tuple[int, int, int] | SchemaCandidate:
    """Fetch and summarize one game's achievements with retry handling."""
    params = {"key": config.API_KEY.get(), "steamid": config.STEAM_ID, "appid": appid}
    response, response_text = get_limited_response(
        get_session(),
        "https://api.steampowered.com/ISteamUserStats/GetPlayerAchievements/v1/",
        params=params,
        headers={},
        timeout=10,
        allowed_hosts=frozenset({"api.steampowered.com"}),
    )
    if response.status_code == 400:
        try:
            data: object = json.loads(response_text)
        except ValueError:
            data = None
        candidate = _schema_candidate(data, response.status_code)
        if candidate is not None:
            return candidate
    response.raise_for_status()
    data = json.loads(response_text)
    candidate = _schema_candidate(data, response.status_code)
    if candidate is not None:
        return candidate
    achievements = parse_achievements_response(data)
    return (
        appid,
        len(achievements),
        sum(1 for achievement in achievements if achievement.get("achieved") == 1),
    )


def fetch_achievements(appid: int) -> tuple[int, int | None, int | None]:
    """Fetch one game's achievement totals, logging recoverable failures."""
    try:
        result = _fetch_achievements_with_retry(appid)
        if isinstance(result, tuple):
            return result
        if _schema_confirms_no_achievements(appid, result):
            return appid, 0, 0
        log(
            f"Achievement data unavailable for {appid}: "
            "Steam schema does not confirm zero achievements.",
            source="fetch_achievements",
            level="warning",
        )
        return appid, None, None
    except (req_exceptions.RequestException, ValueError) as error:
        log(
            f"Failed to load achievements for {appid}: {error}",
            source="fetch_achievements",
        )
        return appid, None, None


def fetch_games() -> list[Game]:
    """Fetch the games owned by the configured Steam user."""
    params = {
        "key": config.API_KEY.get(),
        "steamid": config.STEAM_ID,
        "include_appinfo": True,
        "include_played_free_games": True,
        "skip_unvetted_apps": config.SKIP_UNVETTED_APPS,
    }
    response, response_text = get_limited_response(
        get_session(),
        "https://api.steampowered.com/IPlayerService/GetOwnedGames/v1/",
        params=params,
        headers={},
        timeout=10,
        allowed_hosts=frozenset({"api.steampowered.com"}),
    )
    response.raise_for_status()
    games = parse_games_response(json.loads(response_text))
    log(f"Game list loaded: {len(games)} games", source="fetch_games")
    return games


def fetch_recent_games() -> list[Game]:
    """Fetch Steam's recently played games, without assuming exact timestamps."""
    response, response_text = get_limited_response(
        get_session(),
        "https://api.steampowered.com/IPlayerService/GetRecentlyPlayedGames/v1/",
        params={"key": config.API_KEY.get(), "steamid": config.STEAM_ID, "count": 0},
        headers={},
        timeout=10,
        allowed_hosts=frozenset({"api.steampowered.com"}),
    )
    response.raise_for_status()
    data: object = json.loads(response_text)
    if not isinstance(data, Mapping):
        raise ValueError("Steam recent-games response must be a JSON object")
    payload = cast(Mapping[str, object], data)
    response_data = payload.get("response")
    if isinstance(response_data, Mapping):
        recent = cast(Mapping[str, object], response_data)
        if recent.get("total_count") == 0 and "games" not in recent:
            return []
    return parse_games_response(payload)


@retry(
    wait=wait_for_achievement_retry,
    stop=stop_after_attempt(MAX_RETRY_ATTEMPTS + 1),
    retry=retry_if_exception(is_retryable_achievement_error),
    reraise=True,
)
def _fetch_release_year_batch(appids: list[int]) -> tuple[dict[int, int], set[int]]:
    """Fetch original release years, falling back to Steam release dates."""
    request_data = {
        "ids": [{"appid": appid} for appid in appids],
        "context": {"language": "english", "country_code": "US"},
        "data_request": {
            "include_release": True,
            "include_best_purchase_option": False,
        },
    }
    response, response_text = get_limited_response(
        get_session(),
        "https://api.steampowered.com/IStoreBrowseService/GetItems/v1/",
        params={"input_json": json.dumps(request_data, separators=(",", ":"))},
        headers={},
        timeout=10,
        allowed_hosts=frozenset({"api.steampowered.com"}),
    )
    response.raise_for_status()
    payload: object = json.loads(response_text)
    if not isinstance(payload, Mapping):
        raise ValueError("Steam Store items response must be an object")
    response_data: object = cast(Mapping[str, object], payload).get("response")
    if not isinstance(response_data, Mapping):
        raise ValueError("Steam Store items response is missing 'response'")
    items: object = cast(Mapping[str, object], response_data).get("store_items")
    if not isinstance(items, list):
        raise ValueError("Steam Store items response is missing 'store_items'")
    requested = set(appids)
    years: dict[int, int] = {}
    fallback_candidates = requested.copy()
    for raw_item in cast(list[object], items):
        if not isinstance(raw_item, Mapping):
            continue
        item = cast(Mapping[str, object], raw_item)
        appid = item.get("appid")
        release: object = item.get("release")
        if (
            isinstance(appid, bool)
            or not isinstance(appid, int)
            or appid not in requested
            or item.get("success") != 1
            or not isinstance(release, Mapping)
        ):
            continue
        release = cast(Mapping[str, object], release)
        if release.get("is_coming_soon") is True:
            fallback_candidates.discard(appid)
            continue
        for field in ("original_release_date", "steam_release_date"):
            timestamp = release.get(field)
            if isinstance(timestamp, bool) or not isinstance(timestamp, int):
                continue
            if timestamp <= 0:
                continue
            try:
                year = datetime.datetime.fromtimestamp(
                    timestamp, datetime.timezone.utc
                ).year
            except (ValueError, OverflowError, OSError):
                continue
            if 1900 <= year <= 2099:
                years[appid] = year
                break
    return years, fallback_candidates - years.keys()


def _fetch_store_release_year(appid: int) -> int | None:
    """Fetch an unambiguous released game's year from its Store detail record."""
    response, response_text = get_limited_response(
        get_session(),
        "https://store.steampowered.com/api/appdetails",
        params={
            "appids": appid,
            "filters": "release_date",
            "l": "english",
            "cc": "us",
        },
        headers={},
        timeout=10,
        allowed_hosts=frozenset({"store.steampowered.com"}),
    )
    response.raise_for_status()
    payload: object = json.loads(response_text)
    if not isinstance(payload, Mapping):
        raise ValueError(f"Steam Store response for {appid} must be an object")
    entry: object = cast(Mapping[str, object], payload).get(str(appid))
    if not isinstance(entry, Mapping):
        raise ValueError(f"Steam Store response for {appid} has invalid status")
    entry = cast(Mapping[str, object], entry)
    if not isinstance(entry.get("success"), bool):
        raise ValueError(f"Steam Store response for {appid} has invalid status")
    if entry["success"] is False:
        return None
    data: object = entry.get("data")
    if not isinstance(data, Mapping):
        raise ValueError(f"Steam Store response for {appid} has invalid data")
    release: object = cast(Mapping[str, object], data).get("release_date")
    if not isinstance(release, Mapping):
        raise ValueError(f"Steam Store response for {appid} has invalid release data")
    release = cast(Mapping[str, object], release)
    if release.get("coming_soon") is not False:
        return None
    date = release.get("date")
    if not isinstance(date, str):
        return None
    date = date.strip()
    if re.fullmatch(r"(?:19|20)\d{2}", date):
        return int(date)
    match = re.fullmatch(
        r"(?:(?P<month1>[A-Za-z]+)\s+(?P<day1>\d{1,2})|"
        r"(?P<day2>\d{1,2})\s+(?P<month2>[A-Za-z]+)),?\s+"
        r"(?P<year>(?:19|20)\d{2})",
        date,
    )
    if match is None:
        return None
    months = (
        "january",
        "february",
        "march",
        "april",
        "may",
        "june",
        "july",
        "august",
        "september",
        "october",
        "november",
        "december",
    )
    month_name = (match.group("month1") or match.group("month2")).casefold()
    month = next(
        (
            index
            for index, name in enumerate(months, 1)
            if month_name in (name, name[:3])
        ),
        0,
    )
    try:
        return datetime.date(
            int(match.group("year")),
            month,
            int(match.group("day1") or match.group("day2")),
        ).year
    except ValueError:
        return None


def fetch_release_years(appids: Iterable[int]) -> dict[int, int]:
    """Look up release years in bounded batches, logging failed requests."""
    unique_appids = sorted(set(appids))
    years: dict[int, int] = {}
    fallback_candidates: set[int] = set()
    for offset in range(0, len(unique_appids), STORE_BATCH_SIZE):
        batch = unique_appids[offset : offset + STORE_BATCH_SIZE]
        try:
            batch_years, candidates = _fetch_release_year_batch(batch)
            years.update(batch_years)
            fallback_candidates.update(candidates)
        except (req_exceptions.RequestException, ValueError) as error:
            log(
                f"Failed to load release years for a batch of {len(batch)} games: "
                f"{error}",
                source="fetch_release_years",
                level="warning",
            )
    fallback = sorted(fallback_candidates)
    if len(fallback) > STORE_FALLBACK_LIMIT:
        log(
            f"Store release-date fallback limited to {STORE_FALLBACK_LIMIT} of "
            f"{len(fallback)} games.",
            source="fetch_release_years",
            level="warning",
        )
    for index, appid in enumerate(fallback[:STORE_FALLBACK_LIMIT]):
        if index:
            time.sleep(STORE_FALLBACK_DELAY)
        try:
            year = _fetch_store_release_year(appid)
        except (req_exceptions.RequestException, ValueError) as error:
            log(
                f"Failed to load Store release date for {appid}: {error}",
                source="fetch_release_years",
                level="warning",
            )
            if (
                isinstance(error, req_exceptions.HTTPError)
                and error.response is not None
                and error.response.status_code == 429
            ):
                break
            continue
        if year is not None:
            years[appid] = year
    return years


@retry(
    wait=wait_for_achievement_retry,
    stop=stop_after_attempt(MAX_RETRY_ATTEMPTS + 1),
    retry=retry_if_exception(is_retryable_achievement_error),
    reraise=True,
)
def _fetch_store_game_name(appid: int) -> str | None:
    """Fetch a validated Store title, or None when Steam reports no entry."""
    response, response_text = get_limited_response(
        get_session(),
        "https://store.steampowered.com/api/appdetails",
        params={"appids": appid, "filters": "basic"},
        headers={},
        timeout=10,
        allowed_hosts=frozenset({"store.steampowered.com"}),
    )
    response.raise_for_status()
    payload: object = json.loads(response_text)
    if not isinstance(payload, Mapping):
        raise ValueError(f"Steam Store response for {appid} must be a JSON object")
    payload = cast(Mapping[str, object], payload)
    entry: object = payload.get(str(appid))
    if not isinstance(entry, Mapping):
        raise ValueError(f"Steam Store response for {appid} has invalid status")
    entry = cast(Mapping[str, object], entry)
    if not isinstance(entry.get("success"), bool):
        raise ValueError(f"Steam Store response for {appid} has invalid status")
    if not entry["success"]:
        return None
    data: object = entry.get("data")
    if not isinstance(data, Mapping):
        raise ValueError(f"Steam Store response for {appid} has invalid data")
    data = cast(Mapping[str, object], data)
    name: object = data.get("name")
    if not isinstance(name, str) or not name.strip():
        raise ValueError(f"Steam Store response for {appid} has no valid name")
    return name.strip()


def fetch_review_game_names(appids: Iterable[int]) -> dict[int, str]:
    """Resolve missing review game titles from the Steam Store."""
    names: dict[int, str] = {}
    unique_appids = sorted(set(appids))
    if len(unique_appids) > STORE_TITLE_LOOKUP_LIMIT:
        log(
            f"Store title lookup limited to {STORE_TITLE_LOOKUP_LIMIT} of "
            f"{len(unique_appids)} games.",
            source="fetch_review_game_names",
            level="warning",
        )
    for index, appid in enumerate(unique_appids[:STORE_TITLE_LOOKUP_LIMIT]):
        if index:
            time.sleep(STORE_TITLE_LOOKUP_DELAY)
        try:
            name = _fetch_store_game_name(appid)
        except (req_exceptions.RequestException, ValueError) as error:
            log(
                f"Failed to load game title for {appid}: {error}",
                source="fetch_review_game_names",
                level="warning",
            )
            continue
        if name is None:
            log(
                f"Steam Store has no game title for {appid}.",
                source="fetch_review_game_names",
                level="warning",
            )
            continue
        names[appid] = name
    return names
