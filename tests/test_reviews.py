"""Tests for public Steam review extraction."""

import json
from unittest.mock import MagicMock, Mock

import pytest
from _pytest.monkeypatch import MonkeyPatch
from requests import exceptions as req_exceptions

from steam_profile_insights import reviews


def review_page(*blocks: str, script: str = "") -> str:
    """Build a Steam-shaped review page with optional preview script content."""
    return (
        '<div class="review_list"><div id="leftContents">'
        + "".join(blocks)
        + f"</div></div><script>{script}</script>"
    )


def review_block(app_id: int, content: str) -> str:
    """Build a review block with an app link and supplied HTML content."""
    return (
        f'<div class="review_box"><a href="https://store.steampowered.com/'
        f'app/{app_id}/">Game</a><div class="content">{content}</div></div>'
    )


def mock_session(monkeypatch: MonkeyPatch, *pages: str) -> MagicMock:
    """Replace HTTP requests with the supplied pages and return the session mock."""
    session = MagicMock()
    session.__enter__.return_value = session
    session.headers = {}
    responses: list[Mock] = []
    for html in pages:
        response = Mock()
        response.text = html
        responses.append(response)
    session.get.side_effect = responses

    def get_limited_response(
        request_session: MagicMock,
        url: str,
        *,
        params: object,
        headers: object,
        timeout: int,
        allowed_hosts: frozenset[str],
    ) -> tuple[Mock, str]:
        response = request_session.get(
            url,
            params=params,
            headers=headers,
            timeout=timeout,
            stream=True,
            allow_redirects=False,
        )
        return response, response.text

    monkeypatch.setattr(reviews.requests, "Session", lambda: session)
    monkeypatch.setattr(reviews, "get_limited_response", get_limited_response)
    monkeypatch.setattr(reviews.config, "STEAM_VANITY", "example")
    monkeypatch.setattr(reviews.config, "MAX_PAGES", None)
    monkeypatch.setattr(reviews, "log", Mock())
    return session


def test_review_text_preserves_formatting_and_spoilers() -> None:
    """Render headings, lists, spoilers, and empty reviews as text."""
    html = review_page(
        review_block(
            10,
            'Start<br><div class="bb_h1">Heading</div>'
            '<ul class="bb_ul"><li>One</li><li>Two</li></ul>'
            '<span class="bb_spoiler"><span>Secret</span></span>',
        ),
        review_block(20, ""),
    )

    assert reviews.parse_review_page(html, 1) == {
        10: "Start\n\nHeading\nOne\nTwo\nSecret",
        20: "",
    }


def test_review_text_handles_tables_and_preformatted_code() -> None:
    """Keep table separators and whitespace inside preformatted code."""
    html = review_page(
        review_block(
            10,
            '<div class="bb_table">'
            '<div class="bb_table_tr"><div class="bb_table_td"> A </div>'
            '<div class="bb_table_td"> B </div></div>'
            '<div class="bb_table_tr"><div class="bb_table_td">C</div>'
            '<div class="bb_table_td">D</div></div></div>'
            '<br><div class="bb_code">  first\n    second</div>',
        )
    )

    assert reviews.parse_review_page(html, 1) == {
        10: "A\tB\nC\tD\n\n\n  first\n    second"
    }


def test_embedded_link_preview_and_fallback(monkeypatch: MonkeyPatch) -> None:
    """Use embedded preview text and retain the URL when a preview is missing."""
    preview = '<a class="dynamiclink_box"><div>Preview title</div></a>'
    script = f"ReplaceDynamicLink('dynamiclink_0', {json.dumps(preview)})"
    html = review_page(
        review_block(
            10,
            '<a id="dynamiclink_0" href="https://example.com">Original</a><br>'
            '<a id="dynamiclink_1" href="https://example.com">Fallback</a>',
        ),
        script=script,
    )
    logger = Mock()
    monkeypatch.setattr(reviews, "log", logger)

    assert reviews.parse_review_page(html, 1) == {
        10: "Preview title\n\nFallback (https://example.com)"
    }
    logger.assert_called_once()
    assert "keeping the link" in logger.call_args.args[0]


def test_empty_link_preview_keeps_the_original_url() -> None:
    """Retain the original URL when Steam supplies an empty preview."""
    html = review_page(
        review_block(
            10,
            '<a id="dynamiclink_0" href="https://example.com">Label</a>',
        ),
        script="ReplaceDynamicLink('dynamiclink_0', \"\")",
    )

    assert reviews.parse_review_page(html, 1) == {10: "Label (https://example.com)"}


def test_unlimited_pagination_fetches_all_pages(monkeypatch: MonkeyPatch) -> None:
    """Fetch beyond the former limits and stop at the first empty page."""
    pages = [review_page(review_block(app, str(app))) for app in range(1, 26)]
    session = mock_session(monkeypatch, *pages, review_page())

    assert reviews.extract_reviews() == {app: str(app) for app in range(1, 26)}
    assert session.get.call_count == 26
    assert session.get.call_args.kwargs["params"] == {"p": 26}


def test_unlimited_pagination_checks_later_review_content(
    monkeypatch: MonkeyPatch,
) -> None:
    """Reject unsupported content even after the former default limit."""
    pages = [review_page(review_block(app, str(app))) for app in range(1, 6)]
    pages.append(review_page(review_block(6, '<span class="bb_more">More</span>')))
    mock_session(monkeypatch, *pages)

    with pytest.raises(reviews.ReviewExtractionError, match="collapsed text"):
        reviews.extract_reviews()


def test_pagination_warns_when_page_limit_truncates_results(
    monkeypatch: MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Export only the configured pages and warn if the next contains reviews."""
    pages = [review_page(review_block(app, str(app))) for app in (10, 20, 30)]
    session = mock_session(monkeypatch, *pages)
    monkeypatch.setattr(reviews.config, "MAX_PAGES", 2)

    assert reviews.extract_reviews() == {10: "10", 20: "20"}
    assert session.get.call_count == 3
    assert "incomplete" in capsys.readouterr().out


def test_limit_probe_does_not_parse_collapsed_reviews(
    monkeypatch: MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Unsupported collapsed content on the probe page cannot abort the export."""
    mock_session(
        monkeypatch,
        review_page(review_block(10, "One")),
        review_page(review_block(20, '<span class="bb_more">More</span>')),
    )
    monkeypatch.setattr(reviews.config, "MAX_PAGES", 1)

    assert reviews.extract_reviews() == {10: "One"}
    assert "incomplete" in capsys.readouterr().out


def test_pagination_does_not_warn_at_exact_page_limit(
    monkeypatch: MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Do not warn when the probe page contains no additional reviews."""
    mock_session(monkeypatch, review_page(review_block(10, "One")), review_page())
    monkeypatch.setattr(reviews.config, "MAX_PAGES", 1)

    assert reviews.extract_reviews() == {10: "One"}
    assert "Warning" not in capsys.readouterr().out


@pytest.mark.parametrize(
    "html",
    [
        '<div class="error_ctn">Profile not found</div>',
        "<html>Unexpected response</html>",
        review_page('<div class="review_box"><div class="content">Text</div></div>'),
        review_page(review_block(10, 'Text<span class="bb_more">More</span>')),
    ],
)
def test_unavailable_or_unsupported_pages_fail_explicitly(html: str) -> None:
    """Reject error pages, unexpected layouts, and unsupported review content."""
    with pytest.raises(reviews.ReviewExtractionError):
        reviews.parse_review_page(html, 1)


def test_http_errors_are_not_treated_as_empty_reviews(monkeypatch: MonkeyPatch) -> None:
    """Propagate HTTP errors instead of reporting an empty review list."""
    session = mock_session(monkeypatch, "")
    response = Mock()
    response.raise_for_status.side_effect = req_exceptions.HTTPError("HTTP 500")
    session.get.side_effect = [response]
    monkeypatch.setattr(reviews.config, "MAX_PAGES", 1)

    with pytest.raises(req_exceptions.HTTPError):
        reviews.extract_reviews()


def test_http_timeout_is_not_treated_as_an_empty_page(monkeypatch: MonkeyPatch) -> None:
    """Propagate request timeouts instead of reporting an empty page."""
    session = mock_session(monkeypatch)
    session.get.side_effect = req_exceptions.Timeout("Steam timed out")
    monkeypatch.setattr(reviews.config, "MAX_PAGES", 1)

    with pytest.raises(req_exceptions.Timeout):
        reviews.extract_reviews()


def test_duplicate_appids_across_pages_fail(monkeypatch: MonkeyPatch) -> None:
    """Reject repeated app IDs across pages rather than overwrite reviews."""
    mock_session(
        monkeypatch,
        review_page(review_block(10, "One")),
        review_page(review_block(10, "Again")),
    )
    monkeypatch.setattr(reviews.config, "MAX_PAGES", 2)

    with pytest.raises(reviews.ReviewExtractionError, match="repeats"):
        reviews.extract_reviews()
