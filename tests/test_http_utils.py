"""Tests for bounded HTTP response handling."""

from typing import cast
from unittest.mock import Mock

import pytest
import requests

from steam_profile_insights.http_utils import (
    HttpSession,
    HttpTextResponse,
    get_limited_response,
    read_response_text,
)


def response_mock(
    body: bytes = b"",
    *,
    status_code: int = 200,
    headers: dict[str, str] | None = None,
) -> Mock:
    response = Mock()
    response.status_code = status_code
    response.headers = headers or {}
    response.encoding = "utf-8"
    response.iter_content.return_value = [body]
    return response


def test_read_response_text_enforces_declared_and_streamed_size_limits() -> None:
    declared = response_mock(b"")
    declared.headers = {"Content-Length": "6"}
    with pytest.raises(ValueError, match="size limit"):
        read_response_text(cast(HttpTextResponse, declared), max_bytes=5)
    declared.iter_content.assert_not_called()
    declared.close.assert_called_once()

    streamed = response_mock()
    streamed.iter_content.return_value = [b"1234", b"56"]
    with pytest.raises(ValueError, match="size limit"):
        read_response_text(cast(HttpTextResponse, streamed), max_bytes=5)
    streamed.close.assert_called_once()


def test_read_response_text_decodes_body_and_closes_response() -> None:
    response = response_mock("café".encode("utf-8"))

    assert read_response_text(cast(HttpTextResponse, response)) == "café"
    response.close.assert_called_once()


def test_rejects_untrusted_initial_urls_before_request() -> None:
    session = Mock()
    for url in (
        "http://service.test/start",
        "https://user:password@service.test/start",
        "https://service.test:8443/start",
        "https://other.test/start",
    ):
        with pytest.raises(ValueError, match="untrusted"):
            get_limited_response(
                cast(HttpSession, session),
                url,
                params=None,
                headers={},
                timeout=10,
                allowed_hosts=frozenset({"service.test"}),
            )
    session.get.assert_not_called()


def test_follows_same_host_redirect_and_drops_original_query_params() -> None:
    redirect = response_mock(status_code=302, headers={"Location": "/next"})
    final = response_mock(b"ok")
    session = Mock()
    session.get.side_effect = [redirect, final]

    response, body = get_limited_response(
        cast(HttpSession, session),
        "https://service.test/start",
        params={"q": "value"},
        headers={},
        timeout=10,
        allowed_hosts=frozenset({"service.test"}),
    )

    assert response is final
    assert body == "ok"
    assert session.get.call_args_list[0].kwargs["allow_redirects"] is False
    assert session.get.call_args_list[1].kwargs["params"] is None
    assert redirect.close.call_count == 1
    assert final.close.call_count == 1


def test_rejects_redirect_to_untrusted_host() -> None:
    for location in ("https://other.test/next", "https://[invalid"):
        redirect = response_mock(status_code=302, headers={"Location": location})
        session = Mock()
        session.get.return_value = redirect

        with pytest.raises(ValueError, match="untrusted"):
            get_limited_response(
                cast(HttpSession, session),
                "https://service.test/start",
                params=None,
                headers={},
                timeout=10,
                allowed_hosts=frozenset({"service.test"}),
            )

        session.get.assert_called_once()
        redirect.close.assert_called_once()


def test_rejects_redirect_loops() -> None:
    redirect = response_mock(status_code=302, headers={"Location": "/loop"})
    session = Mock()
    session.get.return_value = redirect

    with pytest.raises(requests.TooManyRedirects):
        get_limited_response(
            cast(HttpSession, session),
            "https://service.test/start",
            params=None,
            headers={},
            timeout=10,
            allowed_hosts=frozenset({"service.test"}),
        )

    assert session.get.call_count == 6
