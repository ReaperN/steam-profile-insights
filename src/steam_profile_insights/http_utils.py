"""Helpers for safely consuming responses from external HTTP services."""

from collections.abc import Iterable, Mapping
from typing import Protocol
from urllib.parse import urljoin, urlsplit

import requests

MAX_HTTP_RESPONSE_BYTES = 10 * 1024 * 1024
HTTP_RESPONSE_CHUNK_BYTES = 64 * 1024
MAX_HTTP_REDIRECTS = 5
REDIRECT_STATUS_CODES = frozenset({301, 302, 303, 307, 308})


class HttpResponseError(ValueError):
    """Raised when an external HTTP response violates a safety constraint."""


class HttpTextResponse(Protocol):
    """Response operations needed to read a bounded body."""

    @property
    def headers(self) -> Mapping[str, str]: ...

    @property
    def encoding(self) -> str | None: ...

    def iter_content(self, chunk_size: int) -> Iterable[bytes]: ...

    def close(self) -> None: ...


class HttpResponse(HttpTextResponse, Protocol):
    """Response status and body operations needed by network clients."""

    status_code: int

    def raise_for_status(self) -> None: ...


class HttpSession(Protocol):
    """Minimal session interface for bounded GET requests."""

    def get(
        self,
        url: str,
        *,
        params: Mapping[str, str | int | None] | None,
        headers: Mapping[str, str],
        timeout: int,
        stream: bool,
        allow_redirects: bool,
    ) -> HttpResponse: ...


def read_response_text(
    response: HttpTextResponse,
    *,
    max_bytes: int = MAX_HTTP_RESPONSE_BYTES,
) -> str:
    """Read and decode an HTTP response without exceeding its byte limit."""
    try:
        if max_bytes <= 0:
            raise HttpResponseError("The HTTP response size limit must be positive.")

        content_length = response.headers.get("Content-Length")
        if content_length is not None:
            try:
                declared_length = int(content_length)
            except (TypeError, ValueError):
                declared_length = 0
            if declared_length > max_bytes:
                raise HttpResponseError(
                    f"HTTP response exceeded the {max_bytes}-byte size limit."
                )

        content = bytearray()
        for chunk in response.iter_content(chunk_size=HTTP_RESPONSE_CHUNK_BYTES):
            if not chunk:
                continue
            if len(content) + len(chunk) > max_bytes:
                raise HttpResponseError(
                    f"HTTP response exceeded the {max_bytes}-byte size limit."
                )
            content.extend(chunk)
        encoding = response.encoding or "utf-8"
        try:
            return content.decode(encoding, errors="replace")
        except LookupError:
            return content.decode("utf-8", errors="replace")
    finally:
        response.close()


def get_limited_response(
    session: HttpSession,
    url: str,
    *,
    params: Mapping[str, str | int | None] | None,
    headers: Mapping[str, str],
    timeout: int,
    allowed_hosts: frozenset[str],
) -> tuple[HttpResponse, str]:
    """Follow only same-service HTTPS redirects and cap every response body."""
    current_url = url
    current_params = params
    allowed_hosts = frozenset(host.casefold() for host in allowed_hosts)

    for redirects_followed in range(MAX_HTTP_REDIRECTS + 1):
        try:
            parsed_url = urlsplit(current_url)
            hostname = parsed_url.hostname
            allowed_port = parsed_url.port in {None, 443}
        except ValueError:
            raise HttpResponseError(
                "HTTP request or redirect used an untrusted URL."
            ) from None
        if (
            parsed_url.scheme != "https"
            or hostname is None
            or hostname.casefold() not in allowed_hosts
            or parsed_url.username is not None
            or parsed_url.password is not None
            or not allowed_port
        ):
            raise HttpResponseError("HTTP request or redirect used an untrusted URL.")

        response = session.get(
            current_url,
            params=current_params,
            headers=headers,
            timeout=timeout,
            stream=True,
            allow_redirects=False,
        )
        if response.status_code not in REDIRECT_STATUS_CODES:
            return response, read_response_text(response)

        read_response_text(response)
        location = response.headers.get("Location")
        if not location:
            raise HttpResponseError(
                "HTTP redirect response did not include a location."
            )
        if redirects_followed == MAX_HTTP_REDIRECTS:
            raise requests.TooManyRedirects("Too many HTTP redirects.")

        try:
            current_url = urljoin(current_url, location)
        except ValueError:
            raise HttpResponseError(
                "HTTP request or redirect used an untrusted URL."
            ) from None
        current_params = None

    raise requests.TooManyRedirects("Too many HTTP redirects.")
