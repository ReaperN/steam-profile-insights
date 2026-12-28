"""HTTP-based Steam Community review extraction."""

import json
import re
from itertools import count
from urllib.parse import quote

import requests
from bs4 import BeautifulSoup, Tag
from bs4.element import Comment, NavigableString

from .config import config
from .http_utils import get_limited_response
from .logging_utils import log

_APP_ID = re.compile(r"/app/(\d+)(?:/|$)")
_DYNAMIC_LINK = re.compile(
    r"""ReplaceDynamicLink\(\s*'(dynamiclink_\d+)'\s*,\s*("(?:\\.|[^"\\])*")\s*\)"""
)


class ReviewExtractionError(ValueError):
    """Raised when a Steam review page cannot be safely interpreted."""


def _apply_dynamic_links(soup: BeautifulSoup, page_num: int) -> None:
    """Replace Steam's link placeholders with the HTML embedded in the page."""
    replacements: dict[str, str] = {}
    # Steam embeds preview markup as JSON string arguments; no JavaScript is run.
    for script in soup.find_all("script"):
        if script.string is None:
            continue
        for match in _DYNAMIC_LINK.finditer(str(script.string)):
            try:
                replacement = json.loads(match.group(2))
            except json.JSONDecodeError:
                log(
                    f"Invalid link preview on page {page_num}; keeping the link.",
                    source="extract_reviews",
                    level="warning",
                )
                continue
            if isinstance(replacement, str):
                replacements[match.group(1)] = replacement

    for link in soup.select(".review_box .content a[id^='dynamiclink_']"):
        link_id = link.get("id")
        if not isinstance(link_id, str):
            continue
        markup = replacements.get(link_id)
        if markup is None:
            log(
                f"Link preview unavailable on page {page_num}; keeping the link.",
                source="extract_reviews",
                level="warning",
            )
        if not markup:
            href = link.get("href")
            text = link.get_text(strip=True)
            if isinstance(href, str) and href and href not in text:
                link.append(f" ({href})" if text else href)
        else:
            replacement = BeautifulSoup(markup, "html.parser")
            for child in list(replacement.contents):
                link.insert_before(child)
            link.decompose()


def _render_review(content: Tag) -> str:
    """Render Steam's review HTML as text, including spoiler contents."""
    parts: list[tuple[str, bool]] = []

    def visit(node: object, preformatted: bool = False) -> None:
        """Collect text and layout markers, preserving preformatted whitespace."""
        if isinstance(node, Comment):
            return
        if isinstance(node, NavigableString):
            text = str(node)
            if "\0" in text:
                raise ReviewExtractionError("Review text contains a null character")
            if not preformatted:
                text = re.sub(r"[\t\n\r\f ]+", " ", text)
            parts.append((text, preformatted))
            return
        if not isinstance(node, Tag):
            return
        if node.name == "br":
            parts.append(("\n", preformatted))
            return
        if node.name in {"script", "style", "img"}:
            return

        classes = node.get_attribute_list("class")
        row = node.name == "div" and "bb_table_tr" in classes
        cell = node.name == "div" and (
            "bb_table_td" in classes or "bb_table_th" in classes
        )
        block = (
            not row
            and not cell
            and (
                node.name in {"div", "ul", "ol", "li", "blockquote", "pre", "p"}
                or "dynamiclink_box" in classes
            )
        )
        if block:
            # Null markers distinguish collapsible block boundaries from <br>.
            parts.append(("\0", preformatted))
        for child in node.children:
            visit(child, preformatted or node.name == "pre" or "bb_code" in classes)
        if cell:
            parts.append(("\t", preformatted))
        if row:
            parts.append(
                ("\n" if node.find_next_sibling("div") else "\0", preformatted)
            )
        if block:
            parts.append(("\0", preformatted))

    for child in content.children:
        visit(child)

    groups: list[tuple[str, bool]] = []
    for text, preformatted in parts:
        if groups and groups[-1][1] == preformatted:
            groups[-1] = (groups[-1][0] + text, preformatted)
        else:
            groups.append((text, preformatted))

    result: list[str] = []
    for text, preformatted in groups:
        if preformatted:
            text = text.replace("\0", "\n")
        else:
            text = re.sub(r" +", " ", text)
            text = re.sub(r" *\t *(?=\0|\n|$)", "", text)
            text = re.sub(r" *\t *", "\t", text)
            text = re.sub(r"\0(?: *\0)+", "\0", text)
            text = text.replace("\0", "\n")
            text = re.sub(r" *\n *", "\n", text)
        result.append(text)
    return "".join(result).strip()


def _load_review_page(html: str, page_num: int) -> BeautifulSoup:
    """Reject Steam error pages and pages without the expected review container."""
    soup = BeautifulSoup(html, "html.parser")
    if (
        soup.select_one(".error_ctn")
        or soup.select_one(".review_list #leftContents") is None
    ):
        raise ReviewExtractionError(
            f"Steam review page {page_num} is unavailable or has an unexpected layout"
        )
    return soup


def parse_review_page(html: str, page_num: int) -> dict[int, str]:
    """Validate a Steam Community review page and return its review texts."""
    soup = _load_review_page(html, page_num)
    _apply_dynamic_links(soup, page_num)
    reviews: dict[int, str] = {}
    for block in soup.select(".review_box"):
        if block.select_one(".bb_more") is not None:
            raise ReviewExtractionError(
                f"Steam review page {page_num} contains unsupported collapsed text"
            )
        link = block.select_one("a[href*='/app/']")
        content = block.select_one(".content")
        href = link.get("href") if link is not None else None
        match = _APP_ID.search(href) if isinstance(href, str) else None
        if match is None or content is None:
            raise ReviewExtractionError(
                f"Steam review page {page_num} contains a malformed review"
            )
        app_id = int(match.group(1))
        if app_id in reviews:
            raise ReviewExtractionError(
                f"Steam review page {page_num} contains duplicate AppIDs"
            )
        reviews[app_id] = _render_review(content)
    return reviews


def extract_reviews() -> dict[int, str]:
    """Fetch public review text keyed by Steam AppID from the configured profile."""
    if not config.STEAM_VANITY or (
        config.MAX_PAGES is not None and config.MAX_PAGES < 1
    ):
        raise ReviewExtractionError(
            "A vanity name and, if set, a positive page limit are required"
        )
    base_url = (
        f"https://steamcommunity.com/id/{quote(config.STEAM_VANITY, safe='')}/"
        "recommended/"
    )
    reviews: dict[int, str] = {}
    with requests.Session() as session:
        session.headers["User-Agent"] = "Mozilla/5.0"
        for page_num in count(1):
            log(f"Loading review page {page_num}.", source="extract_reviews")
            response, response_text = get_limited_response(
                session,
                base_url,
                params={"p": page_num},
                headers={},
                timeout=30,
                allowed_hosts=frozenset(
                    {"steamcommunity.com", "www.steamcommunity.com"}
                ),
            )
            response.raise_for_status()
            if config.MAX_PAGES is not None and page_num > config.MAX_PAGES:
                # The extra page is only a truncation probe, not part of the export.
                soup = _load_review_page(response_text, page_num)
                if soup.select_one(".review_box") is not None:
                    message = (
                        f"Review page limit ({config.MAX_PAGES}) reached; "
                        "the review export is incomplete."
                    )
                    log(message, source="extract_reviews", level="warning")
                    print(f"Warning: {message}")
                break
            page_reviews = parse_review_page(response_text, page_num)
            if not page_reviews:
                break
            if reviews.keys() & page_reviews.keys():
                raise ReviewExtractionError(
                    f"Steam review page {page_num} repeats an earlier AppID"
                )
            reviews.update(page_reviews)
    return reviews
