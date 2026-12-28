"""Integration-style unit tests for the Steam exporter modules."""

import csv
import json
import subprocess
import sys
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest
from _pytest.monkeypatch import MonkeyPatch
from requests import Response
from requests import exceptions as req_exceptions

from steam_profile_insights import api, bootstrap, logging_utils
from steam_profile_insights import app as main
from steam_profile_insights import config as config_module
from steam_profile_insights import exports as exports_module
from steam_profile_insights.http_utils import HttpResponseError
from steam_profile_insights.models import Game

FIXTURES_DIR = Path(__file__).parent / "fixtures"
PROJECT_ROOT = Path(__file__).resolve().parent.parent


def load_fixture(name: str) -> object:
    """Load a sanitized API fixture from the test fixture directory."""
    with open(FIXTURES_DIR / name, encoding="utf-8") as file:
        return json.load(file)


@pytest.fixture(autouse=True)
def mock_limited_http(monkeypatch: MonkeyPatch) -> None:
    """Keep API unit tests focused on parsing and orchestration."""

    def get_limited_response(
        session: Mock,
        url: str,
        *,
        params: object,
        headers: object,
        timeout: int,
        allowed_hosts: frozenset[str],
    ) -> tuple[Mock, str]:
        response = session.get(
            url,
            params=params,
            headers=headers,
            timeout=timeout,
            stream=True,
            allow_redirects=False,
        )
        try:
            response_text = json.dumps(response.json())
        except (TypeError, ValueError):
            response_text = ""
        return response, response_text

    monkeypatch.setattr(api, "get_limited_response", get_limited_response)


def test_source_entry_point_bootstraps_before_importing_dependencies(
    tmp_path: Path,
) -> None:
    """Reach bootstrap with site packages unavailable before importing the app."""
    script = f"""
import runpy
import sys
import types

def stop_at_bootstrap():
    print("bootstrap reached")
    raise SystemExit(0)
package = types.ModuleType("steam_profile_insights")
package.__path__ = []
sys.modules["steam_profile_insights"] = package
bootstrap = types.ModuleType("steam_profile_insights.bootstrap")
bootstrap.bootstrap = stop_at_bootstrap
sys.modules["steam_profile_insights.bootstrap"] = bootstrap
runpy.run_path({str(PROJECT_ROOT / "main.py")!r}, run_name="__main__")
"""
    result = subprocess.run(
        [sys.executable, "-S", "-c", script],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert "bootstrap reached" in result.stdout


def test_install_packages_uses_project_dependencies(
    monkeypatch: MonkeyPatch,
) -> None:
    """Install declared project dependencies instead of a separate package list."""
    calls: list[list[str]] = []

    def record_call(command: list[str]) -> int:
        calls.append(command)
        return 0

    monkeypatch.setattr(bootstrap, "PYTHON_BIN", "venv-python")
    monkeypatch.setattr(
        bootstrap.subprocess,
        "check_call",
        record_call,
    )

    bootstrap.install_packages()

    assert calls[-1] == [
        "venv-python",
        "-m",
        "pip",
        "install",
        str(PROJECT_ROOT),
    ]


@pytest.mark.parametrize("skip_via_environment", [False, True])
def test_bootstrap_skip_does_not_claim_isolation(
    monkeypatch: MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    skip_via_environment: bool,
) -> None:
    """Skip bootstrapping without claiming an inactive venv is active."""
    monkeypatch.setattr(bootstrap.sys, "argv", ["main.py"])
    monkeypatch.delenv("NO_VENV_BOOTSTRAP", raising=False)
    if skip_via_environment:
        monkeypatch.setenv("NO_VENV_BOOTSTRAP", "1")
    else:
        bootstrap.sys.argv.append("--no-venv")
    monkeypatch.setattr(bootstrap, "in_venv", lambda: False)
    restart = Mock()
    monkeypatch.setattr(bootstrap, "restart_in_venv", restart)

    bootstrap.bootstrap()

    restart.assert_not_called()
    assert "bootstrap skipped" in capsys.readouterr().out


def test_config_validation_reports_missing_values():
    """Report the first missing required configuration value."""
    config = main.Config(
        API_KEY=main.Secret(None),
        STEAM_ID=None,
        STEAM_VANITY=None,
    )

    with pytest.raises(main.ConfigurationError, match="STEAM_API_KEY"):
        config.validate()


def test_api_key_prefers_keyring(monkeypatch: MonkeyPatch) -> None:
    """Prefer a stored keyring value over the environment variable."""

    def get_password(service: str, username: str) -> str:
        """Simulate a keyring containing an API key."""
        return "keyring-secret"

    monkeypatch.setattr(
        config_module.keyring,
        "get_password",
        get_password,
    )
    monkeypatch.setenv("STEAM_API_KEY", "environment-secret")

    assert config_module.get_api_key() == "keyring-secret"


def test_api_key_falls_back_to_environment(monkeypatch: MonkeyPatch) -> None:
    """Use the environment when the keyring has no API key."""

    def get_password(service: str, username: str) -> None:
        """Simulate a keyring without an API key."""
        return None

    monkeypatch.setattr(
        config_module.keyring,
        "get_password",
        get_password,
    )
    monkeypatch.setenv("STEAM_API_KEY", "environment-secret")

    assert config_module.get_api_key() == "environment-secret"


def test_configure_api_key_stores_in_keyring(monkeypatch: MonkeyPatch) -> None:
    """Store the prompted API key under the expected keyring identifiers."""
    stored: dict[str, str] = {}

    def getpass(prompt: str) -> str:
        """Supply the prompted API key without interactive input."""
        return "new-secret"

    def set_password(service: str, username: str, password: str) -> None:
        """Capture the keyring write for verification."""
        stored.update({"service": service, "username": username, "password": password})

    monkeypatch.setattr(config_module.getpass, "getpass", getpass)
    monkeypatch.setattr(
        config_module.keyring,
        "set_password",
        set_password,
    )

    config_module.configure_api_key()

    assert stored == {
        "service": config_module.KEYRING_SERVICE,
        "username": config_module.KEYRING_USERNAME,
        "password": "new-secret",
    }


def test_mask_secrets_redacts_values(monkeypatch: MonkeyPatch) -> None:
    """Remove configured API keys and SteamIDs from log messages."""
    monkeypatch.setattr(main.config, "API_KEY", main.Secret("secret123"))
    monkeypatch.setattr(main.config, "STEAM_ID", "76561198000000000")
    monkeypatch.setattr(main.config, "STEAM_VANITY", None)

    text = "key=secret123 steamid=76561198000000000"
    result = logging_utils.mask_secrets(text)
    assert result is not None

    assert "secret123" not in result
    assert "76561198000000000" not in result


def test_mask_secrets_does_not_replace_embedded_values(
    monkeypatch: MonkeyPatch,
) -> None:
    """Do not redact configured values embedded in larger alphanumeric strings."""
    monkeypatch.setattr(main.config, "API_KEY", main.Secret("abc123"))
    monkeypatch.setattr(main.config, "STEAM_ID", "76561198000000000")
    monkeypatch.setattr(main.config, "STEAM_VANITY", None)

    result = logging_utils.mask_secrets("fooabc123bar 176561198000000000")

    assert result == "fooabc123bar 176561198000000000"


@pytest.mark.parametrize(
    "identifier",
    ["profile name/ä", "profile%20name%2F%C3%A4", "profile%20name%2f%c3%a4"],
)
def test_mask_secrets_redacts_vanity_in_urls(
    monkeypatch: MonkeyPatch, identifier: str
) -> None:
    """Redact both raw and URL-encoded vanity names."""
    monkeypatch.setattr(main.config, "API_KEY", main.Secret(None))
    monkeypatch.setattr(main.config, "STEAM_ID", None)
    monkeypatch.setattr(main.config, "STEAM_VANITY", "profile name/ä")

    result = logging_utils.mask_secrets(
        f"https://steamcommunity.com/id/{identifier}/recommended/"
    )

    assert result == "https://steamcommunity.com/id/<REDACTED_VANITY>/recommended/"


@pytest.mark.parametrize("vanity", ["Player_Name-123", "player_name-123"])
def test_mask_secrets_redacts_vanity_url_before_overlapping_secrets(
    monkeypatch: MonkeyPatch, vanity: str
) -> None:
    """Redact a complete profile path even when another secret overlaps it."""
    monkeypatch.setattr(main.config, "API_KEY", main.Secret("123"))
    monkeypatch.setattr(main.config, "STEAM_ID", None)
    monkeypatch.setattr(main.config, "STEAM_VANITY", "Player_Name-123")

    result = logging_utils.mask_secrets(
        f"https://steamcommunity.com/id/{vanity}/recommended/"
    )

    assert result == "https://steamcommunity.com/id/<REDACTED>/recommended/"


def test_mask_secrets_redacts_overlapping_values_outside_urls(
    monkeypatch: MonkeyPatch,
) -> None:
    """Redact all of both values even when they overlap in either direction."""
    monkeypatch.setattr(main.config, "API_KEY", main.Secret("key-1234"))
    monkeypatch.setattr(main.config, "STEAM_ID", None)
    monkeypatch.setattr(main.config, "STEAM_VANITY", "1234-profile")

    assert logging_utils.mask_secrets("key-1234-profile") == "<REDACTED>"


def test_mask_secrets_redacts_profile_url_without_configured_vanity(
    monkeypatch: MonkeyPatch,
) -> None:
    """Redact Steam profile paths even when the configured vanity is unavailable."""
    monkeypatch.setattr(main.config, "API_KEY", main.Secret(None))
    monkeypatch.setattr(main.config, "STEAM_ID", None)
    monkeypatch.setattr(main.config, "STEAM_VANITY", None)

    assert (
        logging_utils.mask_secrets(
            "https://steamcommunity.com/id/Other_Name-5/recommended/?p=2"
        )
        == "https://steamcommunity.com/id/<REDACTED_VANITY>/recommended/?p=2"
    )


@pytest.mark.parametrize(
    "host",
    [
        "https://www.steamcommunity.com",
        "https://beta.steamcommunity.com",
        "//steamcommunity.com",
        "https://steamcommunity.com:443",
    ],
)
def test_mask_secrets_redacts_profile_urls_on_steam_subdomains(
    monkeypatch: MonkeyPatch, host: str
) -> None:
    """Redact Steam URLs with subdomains, ports, or no explicit scheme."""
    monkeypatch.setattr(main.config, "API_KEY", main.Secret(None))
    monkeypatch.setattr(main.config, "STEAM_ID", None)
    monkeypatch.setattr(main.config, "STEAM_VANITY", None)

    assert (
        logging_utils.mask_secrets(f"{host}/id/Other_Name/recommended/")
        == f"{host}/id/<REDACTED_VANITY>/recommended/"
    )


@pytest.mark.parametrize("vanity", ["Someone_Else", "Other%20Name", "a" * 40])
def test_mask_secrets_redacts_relative_profile_paths(
    monkeypatch: MonkeyPatch, vanity: str
) -> None:
    """Redact relative request paths even when the vanity is not configured."""
    monkeypatch.setattr(main.config, "API_KEY", main.Secret(None))
    monkeypatch.setattr(main.config, "STEAM_ID", None)
    monkeypatch.setattr(main.config, "STEAM_VANITY", "My_Profile")
    error = req_exceptions.ConnectionError(
        f"Max retries exceeded with url: /id/{vanity}/recommended/?p=1"
    )

    assert logging_utils.mask_secrets(error) == (
        "Max retries exceeded with url: /id/<REDACTED_VANITY>/recommended/?p=1"
    )


@pytest.mark.parametrize("host", ["example.com", "evilsteamcommunity.com"])
def test_mask_secrets_keeps_non_steam_absolute_id_urls(
    monkeypatch: MonkeyPatch, host: str
) -> None:
    """Do not treat an unrelated absolute URL as a Steam profile path."""
    monkeypatch.setattr(main.config, "API_KEY", main.Secret(None))
    monkeypatch.setattr(main.config, "STEAM_ID", None)
    monkeypatch.setattr(main.config, "STEAM_VANITY", None)
    url = f"https://{host}/id/Other_Name/recommended/"

    assert logging_utils.mask_secrets(url) == url


def test_mask_secrets_redacts_vanity_case_insensitively(
    monkeypatch: MonkeyPatch,
) -> None:
    """Redact a configured vanity regardless of letter case."""
    monkeypatch.setattr(main.config, "API_KEY", main.Secret(None))
    monkeypatch.setattr(main.config, "STEAM_ID", None)
    monkeypatch.setattr(main.config, "STEAM_VANITY", "Player_Name-123")

    assert logging_utils.mask_secrets("player_name-123") == "<REDACTED_VANITY>"


@pytest.mark.parametrize(
    "error_type", [req_exceptions.HTTPError, req_exceptions.Timeout]
)
def test_main_handles_review_request_errors_without_exposing_identifiers(
    monkeypatch: MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    error_type: type[req_exceptions.RequestException],
) -> None:
    """Stop review request failures without exposing identifiers or continuing."""
    monkeypatch.setattr(main.config, "API_KEY", main.Secret("test-key"))
    monkeypatch.setattr(main.config, "STEAM_ID", "76561198000000000")
    monkeypatch.setattr(main.config, "STEAM_VANITY", "profile name")
    logger = Mock()
    monkeypatch.setattr(logging_utils, "logger", logger)
    error = error_type(
        "request failed: https://steamcommunity.com/id/profile%20name/recommended/"
        "?key=test-key&steamid=76561198000000000"
    )
    monkeypatch.setattr(main, "extract_reviews", Mock(side_effect=error))
    fetch_games = Mock()
    monkeypatch.setattr(main, "fetch_games", fetch_games)

    with pytest.raises(SystemExit) as exc_info:
        main.main(["--no-gui"])

    assert exc_info.value.code == 1
    assert exc_info.value.__suppress_context__
    output = capsys.readouterr()
    assert "Failed to load reviews" in output.err
    assert "profile" not in output.out + output.err
    logged = logger.error.call_args.args[0]
    assert "profile%20name" not in logged
    assert "test-key" not in logged
    assert "76561198000000000" not in logged
    assert "<REDACTED_VANITY>" in logged
    fetch_games.assert_not_called()


def test_main_masks_relative_profile_path_in_review_request_error(
    monkeypatch: MonkeyPatch,
) -> None:
    """Redact a different profile in a relative URL before logging an error."""
    monkeypatch.setattr(main.config, "API_KEY", main.Secret("test-key"))
    monkeypatch.setattr(main.config, "STEAM_ID", "76561198000000000")
    monkeypatch.setattr(main.config, "STEAM_VANITY", "My_Profile")
    logger = Mock()
    monkeypatch.setattr(logging_utils, "logger", logger)
    error = req_exceptions.ConnectionError(
        "Max retries exceeded with url: /id/Someone_Else/recommended/?p=1"
    )
    monkeypatch.setattr(main, "extract_reviews", Mock(side_effect=error))

    with pytest.raises(SystemExit) as exc_info:
        main.main(["--no-gui"])

    assert exc_info.value.code == 1
    logged = logger.error.call_args.args[0]
    assert "/id/<REDACTED_VANITY>/recommended/" in logged
    assert "Someone_Else" not in logged


@pytest.mark.parametrize("status_code", [200, 502])
def test_main_handles_owned_game_failures_without_exposing_credentials(
    monkeypatch: MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    status_code: int,
) -> None:
    """Stop failed or invalid game responses without exposing request credentials."""
    monkeypatch.setattr(main.config, "API_KEY", main.Secret("test-key"))
    monkeypatch.setattr(main.config, "STEAM_ID", "76561198000000000")
    monkeypatch.setattr(main.config, "STEAM_VANITY", "test-profile")
    logger = Mock()
    monkeypatch.setattr(logging_utils, "logger", logger)
    monkeypatch.setattr(main, "extract_reviews", Mock(return_value={}))
    save = Mock()
    monkeypatch.setattr(main, "save_outputs", save)

    response = Response()
    response.status_code = status_code
    response.url = (
        "https://api.steampowered.com/IPlayerService/GetOwnedGames/v1/"
        "?key=test-key&steamid=76561198000000000"
    )
    monkeypatch.setattr(response, "json", lambda: {"response": {"games": "invalid"}})
    session = Mock()
    session.get.return_value = response
    monkeypatch.setattr(api, "get_session", lambda: session)

    with pytest.raises(SystemExit) as exc_info:
        main.main(["--no-gui"])

    assert exc_info.value.code == 1
    assert exc_info.value.__suppress_context__
    output = capsys.readouterr()
    assert "Failed to load games" in output.err
    logged = logger.error.call_args.args[0]
    for text in (output.out, output.err, logged):
        assert "test-key" not in text
        assert "76561198000000000" not in text
    assert "502" in logged if status_code == 502 else "response.games" in logged
    save.assert_not_called()


@pytest.mark.parametrize("failure_at", [1, 2])
def test_main_reports_csv_replacement_failure(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    failure_at: int,
) -> None:
    """Report replacement failures and warn when exports may be inconsistent."""
    monkeypatch.setattr(main.config, "API_KEY", main.Secret("test-key"))
    monkeypatch.setattr(main.config, "STEAM_ID", "76561198000000000")
    monkeypatch.setattr(main.config, "STEAM_VANITY", "test-profile")
    reviews_path = tmp_path / "reviews.csv"
    achievements_path = tmp_path / "achievements.csv"
    reviews_path.write_text("old reviews", encoding="utf-8")
    achievements_path.write_text("old achievements", encoding="utf-8")
    monkeypatch.setattr(main.config, "REVIEWS_FILE", str(reviews_path))
    monkeypatch.setattr(main.config, "ACHIEVEMENTS_FILE", str(achievements_path))
    logger = Mock()
    monkeypatch.setattr(logging_utils, "logger", logger)
    monkeypatch.setattr(main, "extract_reviews", Mock(return_value={}))
    monkeypatch.setattr(main, "fetch_games", Mock(return_value=[]))
    monkeypatch.setattr(main, "fetch_recent_games", Mock(return_value=[]))
    monkeypatch.setattr(main, "fetch_review_game_names", Mock(return_value={}))
    monkeypatch.setattr(main, "fetch_all_achievements", Mock(return_value={}))
    dashboard = Mock()
    monkeypatch.setattr(main, "_open_dashboard", dashboard)
    original_replace = exports_module.os.replace
    calls = 0

    def replace(src: str | Path, dst: str | Path) -> None:
        nonlocal calls
        calls += 1
        if calls == failure_at:
            raise OSError("test-key 76561198000000000: simulated failure")
        original_replace(src, dst)

    monkeypatch.setattr(exports_module.os, "replace", replace)

    with pytest.raises(SystemExit) as exc_info:
        main.main([])

    assert exc_info.value.code == 1
    assert exc_info.value.__suppress_context__
    output = capsys.readouterr()
    assert "files may be from different runs" in output.err
    assert "DONE!" not in output.out
    for text in (output.out, output.err, logger.error.call_args.args[0]):
        assert "test-key" not in text
        assert "76561198000000000" not in text
    assert (reviews_path.read_text(encoding="utf-8") == "old reviews") == (
        failure_at == 1
    )
    assert achievements_path.read_text(encoding="utf-8") == "old achievements"
    assert list(tmp_path.glob("*.tmp")) == []
    dashboard.assert_not_called()


def test_calculate_retry_delay_preserves_retry_after(
    monkeypatch: MonkeyPatch,
) -> None:
    """Honor Retry-After within the cap and clamp negative delays."""

    def fixed_uniform(start: float, end: float) -> float:
        """Return the upper jitter bound for a deterministic assertion."""
        return end

    monkeypatch.setattr(
        api.random,
        "uniform",
        fixed_uniform,
    )

    assert main.calculate_retry_delay(10, 60, preserve_delay=True) == 20
    assert main.calculate_retry_delay(-1, 30) == 0


def test_non_retryable_achievement_statuses():
    """Client errors other than rate limiting are not retried."""
    for status_code in (400, 401, 403, 404, 409, 410, 422):
        response = Response()
        response.status_code = status_code
        error = req_exceptions.HTTPError(response=response)
        assert not main.is_retryable_achievement_error(error)
    assert not main.is_retryable_achievement_error(HttpResponseError("oversized"))
    assert not main.is_retryable_achievement_error(req_exceptions.TooManyRedirects())


def test_fetch_all_achievements_includes_games_without_playtime(
    monkeypatch: MonkeyPatch,
) -> None:
    """Request achievements for owned games with and without recorded playtime."""
    requested_appids: list[int] = []

    def fetch_achievements(appid: int) -> tuple[int, int, int]:
        """Record the requested game and return fixed achievement totals."""
        requested_appids.append(appid)
        return appid, 10, 2

    monkeypatch.setattr(main.config, "MAX_WORKERS", 1)
    monkeypatch.setattr(main, "fetch_achievements", fetch_achievements)

    result = main.fetch_all_achievements(
        [
            {"appid": 10, "name": "Unplayed", "playtime_forever": 0},
            {"appid": 20, "name": "Played", "playtime_forever": 60},
        ]
    )

    assert set(requested_appids) == {10, 20}
    assert result == {
        10: main.AchievementResult(total=10, unlocked=2),
        20: main.AchievementResult(total=10, unlocked=2),
    }


def test_retryable_achievement_status():
    """Rate limiting and server errors are retried."""
    for status_code in (429, 500, 502, 503, 599):
        response = Response()
        response.status_code = status_code
        error = req_exceptions.HTTPError(response=response)
        assert main.is_retryable_achievement_error(error)


@pytest.mark.parametrize("skip_unvetted", [False, True])
def test_fetch_games_uses_steam_api_response(
    monkeypatch: MonkeyPatch, skip_unvetted: bool
) -> None:
    """Validate and return the owned-game records from the API response."""
    session = Mock()
    response = Mock()
    response.json.return_value = load_fixture("owned_games.json")
    session.get.return_value = response
    monkeypatch.setattr(api, "get_session", lambda: session)
    monkeypatch.setattr(main.config, "API_KEY", main.Secret("test-key"))
    monkeypatch.setattr(main.config, "STEAM_ID", "test-steamid")
    monkeypatch.setattr(main.config, "SKIP_UNVETTED_APPS", skip_unvetted)

    games = main.fetch_games()

    assert games == [{"appid": 10, "name": "Example Game", "playtime_forever": 120}]
    response.raise_for_status.assert_called_once_with()
    session.get.assert_called_once()
    assert session.get.call_args.kwargs["params"]["skip_unvetted_apps"] is skip_unvetted


def test_fetch_recent_games_parses_without_inventing_timestamps(
    monkeypatch: MonkeyPatch,
) -> None:
    session = Mock()
    session.get.return_value.json.return_value = {
        "response": {
            "total_count": 1,
            "games": [{"appid": 20, "name": "Recent", "playtime_forever": 50}],
        }
    }
    monkeypatch.setattr(api, "get_session", lambda: session)
    assert api.fetch_recent_games() == [
        {"appid": 20, "name": "Recent", "playtime_forever": 50}
    ]
    assert session.get.call_args.kwargs["params"]["count"] == 0
    session.get.return_value.json.return_value = {"response": {"total_count": 0}}
    assert api.fetch_recent_games() == []
    session.get.return_value.json.return_value = {"response": {}}
    with pytest.raises(ValueError):
        api.fetch_recent_games()


def test_release_years_use_batches_and_prefer_original_dates(
    monkeypatch: MonkeyPatch,
) -> None:
    first = Mock()
    first.json.return_value = {
        "response": {
            "store_items": [
                {
                    "appid": 1,
                    "success": 1,
                    "release": {
                        "original_release_date": 978307200,
                        "steam_release_date": 1483228800,
                    },
                },
                {
                    "appid": 2,
                    "success": 1,
                    "release": {
                        "original_release_date": 0,
                        "steam_release_date": 1262304000,
                    },
                },
                {
                    "appid": 3,
                    "success": 1,
                    "release": {
                        "steam_release_date": 1483228800,
                        "is_coming_soon": True,
                    },
                },
                {"appid": 4, "success": 1, "release": {"steam_release_date": True}},
            ]
        }
    }
    second = Mock()
    second.json.return_value = {
        "response": {
            "store_items": [
                {
                    "appid": 101,
                    "success": 1,
                    "release": {"steam_release_date": 1483228800},
                }
            ]
        }
    }
    session = Mock()
    session.get.side_effect = [first, second]
    monkeypatch.setattr(api, "get_session", lambda: session)
    fallback = Mock(return_value=None)
    monkeypatch.setattr(api, "_fetch_store_release_year", fallback)
    monkeypatch.setattr(api.time, "sleep", Mock())
    assert api.fetch_release_years(range(1, 102)) == {1: 2001, 2: 2010, 101: 2017}
    assert session.get.call_count == 2
    queries = [
        json.loads(call.kwargs["params"]["input_json"])
        for call in session.get.call_args_list
    ]
    assert [len(query["ids"]) for query in queries] == [100, 1]
    assert queries[0]["context"]["country_code"] == "US"
    assert 3 not in [call.args[0] for call in fallback.call_args_list]


def test_release_year_batch_failure_does_not_discard_other_batches(
    monkeypatch: MonkeyPatch,
) -> None:
    batch = Mock(
        side_effect=[req_exceptions.ConnectionError("offline"), ({101: 2017}, set())]
    )
    logger = Mock()
    monkeypatch.setattr(api, "_fetch_release_year_batch", batch)
    monkeypatch.setattr(api, "log", logger)
    assert api.fetch_release_years(range(1, 102)) == {101: 2017}
    logger.assert_called_once()


@pytest.mark.parametrize(
    ("release", "expected"),
    [
        ({"coming_soon": False, "date": "Mar 1, 2004"}, 2004),
        ({"coming_soon": False, "date": "21 May, 2010"}, 2010),
        ({"coming_soon": False, "date": "1998"}, 1998),
        ({"coming_soon": True, "date": "Mar 1, 2026"}, None),
        ({"coming_soon": False, "date": "Coming soon 2026"}, None),
        ({"coming_soon": False, "date": "TBA 1, 2026"}, None),
        ({"coming_soon": False, "date": "Feb 30, 2020"}, None),
        ({"coming_soon": False, "date": ""}, None),
        ({"date": "Mar 1, 2004"}, None),
    ],
)
def test_store_release_year_validates_dates(
    monkeypatch: MonkeyPatch, release: dict[str, object], expected: int | None
) -> None:
    response = Mock()
    response.json.return_value = {
        "10": {"success": True, "data": {"release_date": release}}
    }
    session = Mock()
    session.get.return_value = response
    monkeypatch.setattr(api, "get_session", lambda: session)
    assert api._fetch_store_release_year(10) == expected  # pyright: ignore[reportPrivateUsage]


def test_release_year_fallback_only_for_missing_and_successful_batches(
    monkeypatch: MonkeyPatch,
) -> None:
    batch = Mock(
        side_effect=[({1: 2001}, {2, 3}), req_exceptions.ConnectionError("offline")]
    )
    fallback = Mock(side_effect=[2002, None])
    monkeypatch.setattr(api, "_fetch_release_year_batch", batch)
    monkeypatch.setattr(api, "_fetch_store_release_year", fallback)
    monkeypatch.setattr(api.time, "sleep", Mock())
    assert api.fetch_release_years(range(1, 102)) == {1: 2001, 2: 2002}
    assert [call.args[0] for call in fallback.call_args_list] == [2, 3]


def test_release_year_fallback_stops_on_rate_limit(monkeypatch: MonkeyPatch) -> None:
    response = Response()
    response.status_code = 429
    fallback = Mock(side_effect=req_exceptions.HTTPError(response=response))
    monkeypatch.setattr(
        api, "_fetch_release_year_batch", Mock(return_value=({}, {1, 2}))
    )
    monkeypatch.setattr(api, "_fetch_store_release_year", fallback)
    assert api.fetch_release_years([1, 2]) == {}
    fallback.assert_called_once_with(1)


def test_release_year_fallback_is_bounded(monkeypatch: MonkeyPatch) -> None:
    fallback = Mock(return_value=None)
    logger = Mock()
    monkeypatch.setattr(
        api, "_fetch_release_year_batch", Mock(return_value=({}, set(range(1, 41))))
    )
    monkeypatch.setattr(api, "_fetch_store_release_year", fallback)
    monkeypatch.setattr(api.time, "sleep", Mock())
    monkeypatch.setattr(api, "log", logger)
    assert api.fetch_release_years(range(1, 41)) == {}
    assert fallback.call_count == api.STORE_FALLBACK_LIMIT
    logger.assert_called_once()


@pytest.mark.parametrize("fails", [False, True])
def test_main_keeps_recent_only_games_out_of_achievement_requests(
    monkeypatch: MonkeyPatch, capsys: pytest.CaptureFixture[str], fails: bool
) -> None:
    owned: list[Game] = [{"appid": 1, "name": "Owned", "playtime_forever": 20}]
    recent: list[Game] = [
        {"appid": 1, "name": "Owned", "playtime_forever": 20},
        {"appid": 2, "name": "Recent", "playtime_forever": 30},
    ]

    def validate(_config: main.Config) -> None:
        pass

    monkeypatch.setattr(main.Config, "validate", validate)
    monkeypatch.setattr(main, "extract_reviews", Mock(return_value={}))
    monkeypatch.setattr(main, "fetch_games", Mock(return_value=owned))
    recent_fetch = Mock(
        side_effect=req_exceptions.Timeout("offline") if fails else None,
        return_value=recent,
    )
    monkeypatch.setattr(main, "fetch_recent_games", recent_fetch)
    monkeypatch.setattr(main, "fetch_review_game_names", Mock(return_value={}))
    achievements = Mock(return_value={})
    monkeypatch.setattr(main, "fetch_all_achievements", achievements)
    monkeypatch.setattr(
        main, "fetch_release_years", Mock(return_value={1: 2000, 2: 2020})
    )
    save = Mock()
    monkeypatch.setattr(main, "save_outputs", save)
    monkeypatch.setattr(main, "_open_dashboard", Mock())
    main.main([])
    achievements.assert_called_once_with(owned)
    saved_games = save.call_args.args[1]
    assert saved_games == (
        owned
        if fails
        else [*owned, {**recent[1], "recent_only": True, "release_year": 2020}]
    )
    assert (
        "Warning: Recently played games could not be loaded" in capsys.readouterr().out
    ) == fails


def test_fetch_review_game_names_resolves_and_logs_missing_titles(
    monkeypatch: MonkeyPatch,
) -> None:
    """Resolve unique app IDs and log titles the Steam Store cannot supply."""
    session = Mock()
    response = Mock()
    missing_response = Mock()
    response.json.return_value = {
        "20": {"success": True, "data": {"name": "  Other Game  "}}
    }
    missing_response.json.return_value = {"30": {"success": False}}
    session.get.side_effect = [response, missing_response]
    log = Mock()
    monkeypatch.setattr(api, "get_session", lambda: session)
    monkeypatch.setattr(api, "log", log)
    monkeypatch.setattr(api.time, "sleep", Mock())

    assert api.fetch_review_game_names([30, 20, 20]) == {20: "Other Game"}
    assert session.get.call_count == 2
    session.get.assert_any_call(
        "https://store.steampowered.com/api/appdetails",
        params={"appids": 20, "filters": "basic"},
        headers={},
        timeout=10,
        stream=True,
        allow_redirects=False,
    )
    log.assert_called_once()
    assert "30" in log.call_args.args[0]


def test_fetch_review_game_names_logs_request_failures(
    monkeypatch: MonkeyPatch,
) -> None:
    """Log Store request failures and omit their unresolved game titles."""
    fetch = Mock(side_effect=req_exceptions.ConnectionError("offline"))
    log = Mock()
    monkeypatch.setattr(api, "_fetch_store_game_name", fetch)
    monkeypatch.setattr(api, "log", log)

    assert api.fetch_review_game_names([20]) == {}
    log.assert_called_once()
    assert "20" in log.call_args.args[0]


def test_fetch_review_game_names_limits_and_spaces_store_requests(
    monkeypatch: MonkeyPatch,
) -> None:
    def fetch_name(appid: int) -> str:
        return f"Game {appid}"

    fetch = Mock(side_effect=fetch_name)
    logger = Mock()
    sleep = Mock()
    monkeypatch.setattr(api, "_fetch_store_game_name", fetch)
    monkeypatch.setattr(api, "log", logger)
    monkeypatch.setattr(api.time, "sleep", sleep)

    assert api.fetch_review_game_names(range(1, 41)) == {
        appid: f"Game {appid}" for appid in range(1, 31)
    }

    assert [call.args[0] for call in fetch.call_args_list] == list(range(1, 31))
    assert sleep.call_count == api.STORE_TITLE_LOOKUP_LIMIT - 1
    logger.assert_called_once()
    assert "limited to 30 of 40 games" in logger.call_args.args[0]


@pytest.mark.parametrize(
    ("cli_args", "expected_limit", "skip_unvetted"),
    [
        ([], None, False),
        (["--max-review-pages", "7"], 7, False),
        (["--skip-unvetted-apps=true"], None, True),
        (["--skip-unvetted-apps", "true"], None, True),
        (["--skip-unvetted-apps"], None, True),
        (["--skip-unvetted-apps=false"], None, False),
    ],
)
def test_main_resolves_only_missing_review_game_names(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
    cli_args: list[str],
    expected_limit: int | None,
    skip_unvetted: bool,
) -> None:
    """Apply the optional page limit and pass resolved titles to both outputs."""
    reviews = {10: "Owned", 20: "Missing"}
    games = [{"appid": 10, "name": "Owned game", "playtime_forever": 0}]
    resolve = Mock(return_value={20: "Other game"})
    save = Mock()
    dashboard = Mock()

    def validate(_config: main.Config) -> None:
        """Bypass real credential validation for the orchestration test."""
        pass

    def fetch_achievements(_games: list[Game]) -> dict[int, main.AchievementResult]:
        """Return empty achievement data without making API requests."""
        return {}

    monkeypatch.setattr(
        main,
        "config",
        main.Config(API_KEY=main.Secret(None), STEAM_ID=None, STEAM_VANITY=None),
    )
    monkeypatch.setattr(main.Config, "validate", validate)
    log_path = tmp_path / "log.txt"
    log_path.write_text("previous log entries", encoding="utf-8")
    monkeypatch.setattr(main.config, "LOGFILE", str(log_path))
    monkeypatch.setattr(main, "log", Mock())
    monkeypatch.setattr(main, "extract_reviews", lambda: reviews)
    monkeypatch.setattr(main, "fetch_games", lambda: games)
    monkeypatch.setattr(main, "fetch_recent_games", Mock(return_value=[]))
    monkeypatch.setattr(main, "fetch_review_game_names", resolve)
    monkeypatch.setattr(main, "fetch_all_achievements", fetch_achievements)
    monkeypatch.setattr(main, "fetch_release_years", Mock(return_value={}))
    monkeypatch.setattr(main, "save_outputs", save)
    monkeypatch.setattr(main, "_open_dashboard", dashboard)

    main.main(cli_args)

    assert main.config.MAX_PAGES == expected_limit
    assert main.config.SKIP_UNVETTED_APPS is skip_unvetted
    assert log_path.read_text(encoding="utf-8") == "previous log entries"
    resolve.assert_called_once_with({20})
    save.assert_called_once_with(reviews, games, {}, {20: "Other game"})
    dashboard.assert_called_once_with(reviews, games, {}, {20: "Other game"})


@pytest.mark.parametrize("available", ["both", "reviews", "achievements"])
def test_gui_only_loads_existing_exports_without_a_full_run(
    tmp_path: Path, monkeypatch: MonkeyPatch, available: str
) -> None:
    """Open one or both CSVs without credentials, network calls, or overwrites."""
    reviews_path = tmp_path / "reviews.csv"
    achievements_path = tmp_path / "achievements.csv"
    monkeypatch.setattr(main.config, "REVIEWS_FILE", str(reviews_path))
    monkeypatch.setattr(main.config, "ACHIEVEMENTS_FILE", str(achievements_path))
    monkeypatch.setattr(main.config, "MAX_PAGES", None)
    monkeypatch.setattr(main.config, "API_KEY", main.Secret(None))
    monkeypatch.setattr(main.config, "STEAM_ID", None)
    monkeypatch.setattr(main.config, "STEAM_VANITY", None)
    games: list[Game] = [
        {"appid": 10, "name": "Owned", "playtime_forever": 123},
        {"appid": 30, "name": "Unavailable", "playtime_forever": 0},
    ]
    main.save_outputs(
        {10: "A review", 20: "=formula\nSecond line"},
        games,
        {10: main.AchievementResult(10, 4)},
        {20: "Other game"},
    )
    if available == "reviews":
        achievements_path.unlink()
    elif available == "achievements":
        reviews_path.unlink()
    before = {
        path: path.read_bytes()
        for path in (reviews_path, achievements_path)
        if path.exists()
    }
    dashboard = Mock()
    network = Mock(side_effect=AssertionError("Steam must not be contacted"))
    monkeypatch.setattr(main, "_open_dashboard", dashboard)
    monkeypatch.setattr(main, "extract_reviews", network)
    monkeypatch.setattr(main, "fetch_games", network)
    monkeypatch.setattr(main, "fetch_review_game_names", network)
    monkeypatch.setattr(main, "fetch_all_achievements", network)

    main.main(["--gui-only"])

    expected_reviews = (
        {10: "A review", 20: "'=formula\nSecond line"}
        if available != "achievements"
        else {}
    )
    expected_names = (
        {10: "Owned", 20: "Other game"} if available != "achievements" else {}
    )
    expected_games = games if available != "reviews" else []
    expected_achievements = (
        {10: main.AchievementResult(10, 4), 30: main.AchievementResult(None, None)}
        if available != "reviews"
        else {}
    )
    dashboard.assert_called_once_with(
        expected_reviews,
        expected_games,
        expected_achievements,
        expected_names,
        exports_saved=False,
    )
    network.assert_not_called()
    assert {path: path.read_bytes() for path in before} == before


def test_gui_only_requires_at_least_one_export(
    tmp_path: Path, monkeypatch: MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Explain how to create exports rather than starting a surprise full run."""
    monkeypatch.setattr(main.config, "REVIEWS_FILE", str(tmp_path / "reviews.csv"))
    monkeypatch.setattr(main.config, "ACHIEVEMENTS_FILE", str(tmp_path / "games.csv"))
    monkeypatch.setattr(main.config, "MAX_PAGES", None)
    network = Mock()
    monkeypatch.setattr(main, "fetch_games", network)
    with pytest.raises(SystemExit) as error:
        main.main(["--gui-only"])
    assert error.value.code == 2
    assert "Run the application without --gui-only first" in capsys.readouterr().err
    network.assert_not_called()


def test_gui_only_returns_failure_when_dashboard_cannot_open(
    monkeypatch: MonkeyPatch,
) -> None:
    """Report a failed GUI-only launch with a nonzero exit status."""
    monkeypatch.setattr(main.config, "MAX_PAGES", None)
    monkeypatch.setattr(main, "load_outputs", Mock(return_value=({}, [], {}, {})))
    monkeypatch.setattr(main, "_open_dashboard", Mock(return_value=False))
    with pytest.raises(SystemExit) as error:
        main.main(["--gui-only"])
    assert error.value.code == 1


def test_no_venv_option_is_accepted_by_application(
    monkeypatch: MonkeyPatch,
) -> None:
    """Keep the documented source-entry option compatible with CLI parsing."""
    monkeypatch.setattr(main.config, "MAX_PAGES", None)
    monkeypatch.setattr(main, "load_outputs", Mock(return_value=({}, [], {}, {})))
    dashboard = Mock(return_value=True)
    monkeypatch.setattr(main, "_open_dashboard", dashboard)

    main.main(["--no-venv", "--gui-only"])

    dashboard.assert_called_once_with({}, [], {}, {}, exports_saved=False)


@pytest.mark.parametrize(
    "contents",
    [
        "AppID,Review\n10,text\n",
        "AppID,Game Title,Review\n10,Game,text\n10,Other,duplicate\n",
        "AppID,Game Title,Review\nnot-an-id,Game,text\n",
        'AppID,Game Title,Review\n10,Game,"unterminated\n',
    ],
)
def test_gui_only_rejects_malformed_exports(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    contents: str,
) -> None:
    """Reject malformed CSVs rather than opening incomplete dashboard data."""
    reviews_path = tmp_path / "reviews.csv"
    reviews_path.write_text(contents, encoding="utf-8")
    monkeypatch.setattr(main.config, "REVIEWS_FILE", str(reviews_path))
    monkeypatch.setattr(main.config, "ACHIEVEMENTS_FILE", str(tmp_path / "games.csv"))
    monkeypatch.setattr(main.config, "MAX_PAGES", None)
    dashboard = Mock()
    monkeypatch.setattr(main, "_open_dashboard", dashboard)
    with pytest.raises(SystemExit) as error:
        main.main(["--gui-only"])
    assert error.value.code == 2
    assert "Cannot load CSV exports" in capsys.readouterr().err
    dashboard.assert_not_called()


@pytest.mark.parametrize(
    "values",
    [
        "10,Game,NaN,10,5,50",
        "10,Game,-1,10,5,50",
        "10,Game,1,wrong,5,50",
        "10,Game,1,10,-1,50",
        "0,Game,1,10,5,50",
        "10,Game,1,10,11,110",
        "10,Game,1,10,,",
        "10,Game,-1,10,5,50",
    ],
)
def test_gui_only_rejects_invalid_achievement_numbers(
    tmp_path: Path, monkeypatch: MonkeyPatch, values: str
) -> None:
    """Reject malformed achievement counts, IDs, and non-finite playtime."""
    path = tmp_path / "games.csv"
    path.write_text(
        ",".join(exports_module.ACHIEVEMENT_FIELDS) + "\n" + values + "\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(main.config, "REVIEWS_FILE", str(tmp_path / "reviews.csv"))
    monkeypatch.setattr(main.config, "ACHIEVEMENTS_FILE", str(path))
    monkeypatch.setattr(main.config, "MAX_PAGES", None)
    with pytest.raises(SystemExit) as error:
        main.main(["--gui-only"])
    assert error.value.code == 2


def test_gui_only_accepts_large_exported_reviews(
    tmp_path: Path, monkeypatch: MonkeyPatch
) -> None:
    """Previously exported reviews may exceed Python's default CSV field limit."""
    monkeypatch.setattr(main.config, "REVIEWS_FILE", str(tmp_path / "reviews.csv"))
    monkeypatch.setattr(main.config, "ACHIEVEMENTS_FILE", str(tmp_path / "games.csv"))
    original_limit = csv.field_size_limit()
    text = "Review text " * 12000
    main.save_outputs({10: text}, [], {})
    (tmp_path / "games.csv").unlink()
    reviews, _, _, _ = exports_module.load_outputs()
    assert reviews == {10: text}
    assert csv.field_size_limit() == original_limit


@pytest.mark.parametrize(
    "other",
    [
        ["--no-gui"],
        ["--configure-api-key"],
        ["--max-review-pages", "2"],
        ["--skip-unvetted-apps=false"],
    ],
)
def test_gui_only_rejects_incompatible_options(other: list[str]) -> None:
    """Do not silently ignore options that cannot apply to an offline dashboard."""
    with pytest.raises(SystemExit) as error:
        main.main(["--gui-only", *other])
    assert error.value.code == 2


def test_skip_unvetted_rejects_invalid_value() -> None:
    with pytest.raises(SystemExit) as error:
        main.main(["--skip-unvetted-apps=maybe"])
    assert error.value.code == 2


def test_fetch_achievements_uses_steam_api_response(
    monkeypatch: MonkeyPatch,
) -> None:
    """Summarize unlocked and total achievements from the API response."""
    session = Mock()
    response = Mock()
    response.json.return_value = load_fixture("player_achievements.json")
    session.get.return_value = response
    monkeypatch.setattr(api, "get_session", lambda: session)
    monkeypatch.setattr(main.config, "API_KEY", main.Secret("test-key"))
    monkeypatch.setattr(main.config, "STEAM_ID", "test-steamid")

    result = main.fetch_achievements(10)

    assert result == (10, 2, 1)
    response.raise_for_status.assert_called_once_with()
    session.get.assert_called_once()


@pytest.mark.parametrize(
    ("status_code", "playerstats", "schema_game"),
    [
        (
            200,
            {"success": True},
            {
                "gameName": "Example",
                "gameVersion": "1",
                "availableGameStats": {"stats": [{"name": "example"}]},
            },
        ),
        (
            400,
            {"success": False, "error": "Requested app has no stats"},
            {},
        ),
        (
            200,
            {"success": True},
            {"availableGameStats": {"achievements": []}},
        ),
        (
            200,
            {"success": True},
            {"gameName": "", "gameVersion": "1", "availableGameStats": {}},
        ),
        (
            200,
            {"success": True},
            {
                "gameName": "",
                "gameVersion": "1",
                "availableGameStats": {"stats": [{"name": "example"}]},
            },
        ),
    ],
)
def test_fetch_achievements_confirms_no_achievements_with_schema(
    monkeypatch: MonkeyPatch,
    status_code: int,
    playerstats: dict[str, object],
    schema_game: dict[str, object],
) -> None:
    """Return zero only when an observed response is corroborated by the schema."""
    player_response = Mock(status_code=status_code)
    player_response.json.return_value = {"playerstats": playerstats}
    schema_response = Mock(status_code=200)
    schema_response.json.return_value = {"game": schema_game}
    session = Mock()
    session.get.side_effect = [player_response, schema_response]
    monkeypatch.setattr(api, "get_session", lambda: session)
    monkeypatch.setattr(main.config, "API_KEY", main.Secret("test-key"))
    monkeypatch.setattr(main.config, "STEAM_ID", "test-steamid")

    assert main.fetch_achievements(10) == (10, 0, 0)
    assert session.get.call_count == 2
    schema_request = session.get.call_args_list[1]
    assert schema_request.args[0].endswith("/GetSchemaForGame/v2/")
    assert schema_request.kwargs["params"] == {"key": "test-key", "appid": 10}


@pytest.mark.parametrize(
    "schema_game",
    [
        {"availableGameStats": {"achievements": [{"name": "FIRST"}]}},
        {},
        {"gameVersion": "1", "availableGameStats": {}},
        {
            "gameName": "Example",
            "gameVersion": "1",
            "availableGameStats": {"stats": []},
        },
        {
            "gameName": "Example",
            "gameVersion": "1",
            "availableGameStats": {"stats": [{"unexpected": "value"}]},
        },
    ],
)
def test_fetch_achievements_keeps_unconfirmed_schema_unavailable(
    monkeypatch: MonkeyPatch, schema_game: dict[str, object]
) -> None:
    """Do not label existing achievements or inconclusive schema data as zero."""
    player_response = Mock(status_code=200)
    player_response.json.return_value = {"playerstats": {"success": True}}
    schema_response = Mock(status_code=200)
    schema_response.json.return_value = {"game": schema_game}
    session = Mock()
    session.get.side_effect = [player_response, schema_response]
    monkeypatch.setattr(api, "get_session", lambda: session)
    logger = Mock()
    monkeypatch.setattr(api, "log", logger)

    assert main.fetch_achievements(10) == (10, None, None)
    logger.assert_called_once()


def test_fetch_achievements_keeps_schema_errors_unavailable(
    monkeypatch: MonkeyPatch,
) -> None:
    """Do not convert a failed schema request into zero achievements."""
    player_response = Mock(status_code=200)
    player_response.json.return_value = {"playerstats": {"success": True}}
    schema_response = Mock(status_code=403)
    failure_response = Response()
    failure_response.status_code = 403
    schema_response.raise_for_status.side_effect = req_exceptions.HTTPError(
        response=failure_response
    )
    session = Mock()
    session.get.side_effect = [player_response, schema_response]
    monkeypatch.setattr(api, "get_session", lambda: session)
    logger = Mock()
    monkeypatch.setattr(api, "log", logger)

    assert main.fetch_achievements(10) == (10, None, None)
    assert session.get.call_count == 2
    logger.assert_called_once()


def test_fetch_achievements_rejects_unexpected_no_stats_schema(
    monkeypatch: MonkeyPatch,
) -> None:
    """Do not treat an unrecognized schema as the observed empty-game response."""
    player_response = Mock(status_code=400)
    player_response.json.return_value = {
        "playerstats": {"success": False, "error": "Requested app has no stats"}
    }
    schema_response = Mock(status_code=200)
    schema_response.json.return_value = {"game": {"unexpected": "value"}}
    session = Mock()
    session.get.side_effect = [player_response, schema_response]
    monkeypatch.setattr(api, "get_session", lambda: session)
    logger = Mock()
    monkeypatch.setattr(api, "log", logger)

    assert main.fetch_achievements(10) == (10, None, None)
    logger.assert_called_once()


def test_fetch_achievements_retries_invalid_schema_without_reporting_zero(
    monkeypatch: MonkeyPatch,
) -> None:
    """Keep an error-bearing schema unavailable, even when it contains stats."""
    player_response = Mock(status_code=200)
    player_response.json.return_value = {"playerstats": {"success": True}}
    schema_response = Mock(status_code=200)
    schema_response.json.return_value = {
        "game": {
            "gameName": "Example",
            "gameVersion": "1",
            "availableGameStats": {"stats": [{"name": "example"}], "error": "failed"},
        }
    }
    session = Mock()
    session.get.side_effect = [player_response, *([schema_response] * 4)]
    monkeypatch.setattr(api, "get_session", lambda: session)
    logger = Mock()
    monkeypatch.setattr(api, "log", logger)

    def skip_wait(_seconds: float) -> None:
        pass

    monkeypatch.setattr("tenacity.nap.time.sleep", skip_wait)

    assert main.fetch_achievements(10) == (10, None, None)
    assert session.get.call_count == 5
    logger.assert_called_once()


def test_confirmed_achievement_counts_reach_csv(
    tmp_path: Path, monkeypatch: MonkeyPatch
) -> None:
    """Export confirmed empty schemas as zero and leave inconclusive data empty."""
    monkeypatch.setattr(main.config, "MAX_WORKERS", 1)
    monkeypatch.setattr(main.config, "REVIEWS_FILE", str(tmp_path / "reviews.csv"))
    monkeypatch.setattr(
        main.config, "ACHIEVEMENTS_FILE", str(tmp_path / "achievements.csv")
    )
    monkeypatch.setattr(api, "log", Mock())
    monkeypatch.setattr(main, "log", Mock())
    session = Mock()

    def get_response(
        url: str,
        *,
        params: dict[str, object],
        timeout: int,
        **_kwargs: object,
    ) -> Mock:
        assert timeout == 10
        appid = params["appid"]
        response = Mock(status_code=200)
        if "/GetPlayerAchievements/" in url:
            response.json.return_value = {"playerstats": {"success": True}}
        elif appid == 10:
            response.json.return_value = {
                "game": {
                    "gameName": "Example",
                    "gameVersion": "1",
                    "availableGameStats": {"stats": [{"name": "example"}]},
                }
            }
        else:
            response.json.return_value = {
                "game": {"availableGameStats": {"achievements": [{"name": "FIRST"}]}}
            }
        return response

    session.get.side_effect = get_response
    monkeypatch.setattr(api, "get_session", lambda: session)
    games: list[Game] = [
        {"appid": 10, "name": "No achievements", "playtime_forever": 0},
        {"appid": 20, "name": "Inconclusive", "playtime_forever": 0},
    ]

    achievements = main.fetch_all_achievements(games)
    main.save_outputs({}, games, achievements)

    with open(main.config.ACHIEVEMENTS_FILE, encoding="utf-8", newline="") as file:
        rows = list(csv.DictReader(file))
    assert (rows[0]["Achievements Total"], rows[0]["Achievements Unlocked"]) == (
        "0",
        "0",
    )
    assert (rows[1]["Achievements Total"], rows[1]["Achievements Unlocked"]) == (
        "",
        "",
    )


@pytest.mark.parametrize(
    ("status_code", "payload"),
    [
        (400, {"playerstats": {"success": False, "error": "Private profile"}}),
        (
            403,
            {"playerstats": {"success": False, "error": "Requested app has no stats"}},
        ),
        (200, {"playerstats": {"success": False}}),
        (200, {"playerstats": {"success": True, "error": "Unexpected error"}}),
        (200, {"playerstats": {"success": True, "achievements": None}}),
        (200, {"playerstats": {}}),
        (200, {"playerstats": {"success": True}, "error": "Unexpected error"}),
    ],
)
def test_fetch_achievements_rejects_unconfirmed_player_responses(
    monkeypatch: MonkeyPatch, status_code: int, payload: object
) -> None:
    """Do not use schema-based classification for unrelated or malformed replies."""
    response = Mock(status_code=status_code)
    response.json.return_value = payload
    if status_code >= 400:
        failure_response = Response()
        failure_response.status_code = status_code
        response.raise_for_status.side_effect = req_exceptions.HTTPError(
            response=failure_response
        )
    session = Mock()
    session.get.return_value = response
    monkeypatch.setattr(api, "get_session", lambda: session)
    monkeypatch.setattr(api, "log", Mock())

    def skip_wait(_seconds: float) -> None:
        pass

    monkeypatch.setattr("tenacity.nap.time.sleep", skip_wait)

    assert main.fetch_achievements(10) == (10, None, None)
    assert all(
        call.args[0].endswith("/GetPlayerAchievements/v1/")
        for call in session.get.call_args_list
    )


def test_fetch_achievements_does_not_retry_non_json_http_400(
    monkeypatch: MonkeyPatch,
) -> None:
    """Keep an unrecognized HTTP 400 unavailable without querying the schema."""
    response = Mock(status_code=400)
    response.json.side_effect = ValueError("invalid JSON")
    failure_response = Response()
    failure_response.status_code = 400
    response.raise_for_status.side_effect = req_exceptions.HTTPError(
        response=failure_response
    )
    session = Mock()
    session.get.return_value = response
    monkeypatch.setattr(api, "get_session", lambda: session)
    monkeypatch.setattr(api, "log", Mock())

    assert main.fetch_achievements(10) == (10, None, None)
    session.get.assert_called_once()


def test_owned_games_fixture_matches_contract() -> None:
    """Parse the sanitized owned-games fixture into normalized game records."""
    assert main.parse_games_response(load_fixture("owned_games.json")) == [
        {"appid": 10, "name": "Example Game", "playtime_forever": 120}
    ]


@pytest.mark.parametrize("value", [None, 0, -1, True, "1700000000", 10**30])
def test_owned_games_ignores_invalid_last_played_values(value: object) -> None:
    """Malformed or unavailable timestamps do not invalidate the game list."""
    payload = {
        "response": {
            "games": [
                {
                    "appid": 10,
                    "name": "Example",
                    "playtime_forever": 10,
                    "rtime_last_played": value,
                }
            ]
        }
    }
    assert main.parse_games_response(payload) == [
        {"appid": 10, "name": "Example", "playtime_forever": 10}
    ]


def test_owned_games_preserves_last_played_timestamp() -> None:
    game = {"appid": 10, "name": "Example", "playtime_forever": 10}
    assert main.parse_games_response(
        {"response": {"games": [{**game, "rtime_last_played": 1700000000}]}}
    ) == [{**game, "rtime_last_played": 1700000000}]


def test_last_played_survives_csv_round_trip_and_old_exports(
    tmp_path: Path, monkeypatch: MonkeyPatch
) -> None:
    monkeypatch.setattr(main.config, "REVIEWS_FILE", str(tmp_path / "reviews.csv"))
    monkeypatch.setattr(main.config, "ACHIEVEMENTS_FILE", str(tmp_path / "games.csv"))
    games: list[Game] = [
        {
            "appid": 1,
            "name": "API",
            "playtime_forever": 0,
            "rtime_last_played": 1700000000,
            "release_year": 2011,
        },
        {
            "appid": 2,
            "name": "Recent",
            "playtime_forever": 0,
            "recent_only": True,
            "release_year": 2020,
        },
        {"appid": 3, "name": "None", "playtime_forever": 0},
    ]
    main.save_outputs({}, games, {})
    assert exports_module.load_outputs()[1] == games
    path = tmp_path / "games.csv"
    with path.open(encoding="utf-8", newline="") as file:
        rows = list(csv.DictReader(file))
    rows[1][exports_module.LAST_PLAYED_FIELD] = "1600000000"
    rows[1][exports_module.LAST_PLAYED_SOURCE_FIELD] = "Local"
    with path.open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    assert exports_module.load_outputs()[1] == games
    with path.open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=exports_module.ACHIEVEMENT_FIELDS)
        writer.writeheader()
        writer.writerows(
            {key: row[key] for key in exports_module.ACHIEVEMENT_FIELDS} for row in rows
        )
    assert all(
        "rtime_last_played" not in game for game in exports_module.load_outputs()[1]
    )


def test_achievements_fixture_matches_contract() -> None:
    """Parse achievement records from the sanitized API fixture."""
    assert main.parse_achievements_response(
        load_fixture("player_achievements.json")
    ) == [
        {"apiname": "EXAMPLE_ONE", "achieved": 1},
        {"apiname": "EXAMPLE_TWO", "achieved": 0},
    ]


@pytest.mark.parametrize(
    ("parser", "payload"),
    [
        (main.parse_games_response, {"response": {"games": "invalid"}}),
        (
            main.parse_achievements_response,
            {"playerstats": {"achievements": "invalid"}},
        ),
    ],
)
def test_api_parsers_reject_invalid_contracts(
    parser: Any,
    payload: object,
) -> None:
    """Reject API responses whose collections have an invalid type."""
    with pytest.raises(ValueError):
        parser(payload)


@pytest.mark.parametrize(
    ("appid", "playtime"),
    [(0, 0), (-1, 0), (1, -1)],
)
def test_owned_games_reject_invalid_ids_and_negative_playtime(
    appid: int, playtime: int
) -> None:
    with pytest.raises(ValueError, match="invalid appid, name, or playtime"):
        api.parse_games_response(
            {
                "response": {
                    "games": [
                        {
                            "appid": appid,
                            "name": "Example",
                            "playtime_forever": playtime,
                        }
                    ]
                }
            }
        )


@pytest.mark.parametrize("achieved", [-1, 2, True, "1"])
def test_achievement_parser_rejects_non_binary_flags(achieved: object) -> None:
    with pytest.raises(ValueError, match="invalid 'achieved' value"):
        api.parse_achievements_response(
            {"playerstats": {"achievements": [{"achieved": achieved}]}}
        )


def test_save_outputs_writes_reviews_and_achievements(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    """Export review text and calculated achievement progress to separate CSVs."""
    monkeypatch.setattr(main.config, "REVIEWS_FILE", str(tmp_path / "reviews.csv"))
    monkeypatch.setattr(
        main.config, "ACHIEVEMENTS_FILE", str(tmp_path / "achievements.csv")
    )

    main.save_outputs(
        reviews={10: "A review"},
        games=[{"appid": 10, "name": "Example", "playtime_forever": 120}],
        achievements_map={10: main.AchievementResult(total=10, unlocked=4)},
    )

    with open(main.config.REVIEWS_FILE, encoding="utf-8", newline="") as file:
        reviews = list(csv.DictReader(file))
    with open(main.config.ACHIEVEMENTS_FILE, encoding="utf-8", newline="") as file:
        achievements = list(csv.DictReader(file))

    assert reviews == [{"AppID": "10", "Game Title": "Example", "Review": "A review"}]
    assert achievements[0]["Achievements Total"] == "10"
    assert achievements[0]["Achievements Unlocked"] == "4"
    assert achievements[0]["Completion %"] == "40.0"


def test_save_outputs_uses_resolved_review_names(
    tmp_path: Path, monkeypatch: MonkeyPatch
) -> None:
    """Use resolved titles for reviews and prefer owned-game titles when present."""
    monkeypatch.setattr(main.config, "REVIEWS_FILE", str(tmp_path / "reviews.csv"))
    monkeypatch.setattr(
        main.config, "ACHIEVEMENTS_FILE", str(tmp_path / "achievements.csv")
    )

    main.save_outputs(
        reviews={10: "Owned", 20: "Missing", 30: "Unavailable"},
        games=[{"appid": 10, "name": "Owned game", "playtime_forever": 0}],
        achievements_map={},
        review_game_names={10: "Ignored", 20: "=Other game"},
    )

    with open(main.config.REVIEWS_FILE, encoding="utf-8", newline="") as file:
        rows = list(csv.DictReader(file))
    assert [row["Game Title"] for row in rows] == ["Owned game", "'=Other game", ""]


def test_save_outputs_preserves_existing_files_if_staging_fails(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    """Keep both existing exports intact when CSV staging fails."""
    reviews_path = tmp_path / "reviews.csv"
    achievements_path = tmp_path / "achievements.csv"
    reviews_path.write_text("existing reviews", encoding="utf-8")
    achievements_path.write_text("existing achievements", encoding="utf-8")
    monkeypatch.setattr(main.config, "REVIEWS_FILE", str(reviews_path))
    monkeypatch.setattr(main.config, "ACHIEVEMENTS_FILE", str(achievements_path))

    class FailingWriter(csv.DictWriter[Any]):
        """Simulate a CSV writer that fails while writing rows."""

        def writerows(self, rowdicts: Iterable[Mapping[str, Any]]) -> None:
            """Raise the simulated staging failure."""
            raise OSError("simulated CSV write failure")

    monkeypatch.setattr(exports_module.csv, "DictWriter", FailingWriter)

    with pytest.raises(OSError, match="simulated CSV write failure"):
        main.save_outputs(
            reviews={10: "A review"},
            games=[{"appid": 10, "name": "Example", "playtime_forever": 120}],
            achievements_map={},
        )

    assert reviews_path.read_text(encoding="utf-8") == "existing reviews"
    assert achievements_path.read_text(encoding="utf-8") == "existing achievements"
    assert list(tmp_path.glob("*.tmp")) == []


@pytest.mark.parametrize(
    "review",
    ['=HYPERLINK("https://example.com")', "+SUM(1,1)", "-1+1", "@cmd"],
)
def test_save_outputs_neutralizes_spreadsheet_formulas(
    review: str,
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    """Escape formula-leading review and game text in exported CSVs."""
    monkeypatch.setattr(main.config, "REVIEWS_FILE", str(tmp_path / "reviews.csv"))
    monkeypatch.setattr(
        main.config, "ACHIEVEMENTS_FILE", str(tmp_path / "achievements.csv")
    )

    main.save_outputs(
        reviews={10: review},
        games=[{"appid": 10, "name": "=Game", "playtime_forever": 0}],
        achievements_map={},
    )

    with open(main.config.REVIEWS_FILE, encoding="utf-8", newline="") as file:
        exported_review = next(csv.DictReader(file))
    with open(main.config.ACHIEVEMENTS_FILE, encoding="utf-8", newline="") as file:
        exported_game = next(csv.DictReader(file))

    assert exported_review["Review"] == "'" + review
    assert exported_game["Game Title"] == "'=Game"


def test_save_outputs_handles_zero_achievements(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    """Represent a game with zero achievements as zero percent complete."""
    monkeypatch.setattr(main.config, "REVIEWS_FILE", str(tmp_path / "reviews.csv"))
    monkeypatch.setattr(
        main.config, "ACHIEVEMENTS_FILE", str(tmp_path / "achievements.csv")
    )

    main.save_outputs(
        reviews={},
        games=[{"appid": 10, "name": "Example", "playtime_forever": 0}],
        achievements_map={10: main.AchievementResult(total=0, unlocked=0)},
    )

    with open(main.config.ACHIEVEMENTS_FILE, encoding="utf-8", newline="") as file:
        achievements = list(csv.DictReader(file))

    assert achievements[0]["Completion %"] == "0"
