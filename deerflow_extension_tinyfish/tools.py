# Copyright (c) 2026 TinyFish
# SPDX-License-Identifier: MIT

"""DeerFlow ``web_search`` and ``web_fetch`` tools backed by TinyFish.

Select them with ``use:`` in ``config.yaml``, the same way as the bundled
community providers:

* ``deerflow_extension_tinyfish.tools:web_search_tool`` calls TinyFish Search
  (``GET https://api.search.tinyfish.ai``) and returns a JSON list of
  ``{title, url, snippet}``.
* ``deerflow_extension_tinyfish.tools:web_fetch_tool`` calls TinyFish Fetch
  (``POST https://api.fetch.tinyfish.ai``) for one URL and returns the page as
  markdown under a ``# title`` heading.

The key comes from the tool entry's ``api_key`` (use the ``$TINYFISH_API_KEY``
form) or the ``TINYFISH_API_KEY`` environment variable. Queries, URLs, keys and
payload values never reach a log line; diagnostics name only the HTTP status or
the malformed container and its type.

Config resolution and client construction both touch the disk (the config file
and the TLS trust store), so they run on an executor thread; the request itself
is awaited on the event loop.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
from functools import cache
from importlib.metadata import PackageNotFoundError, version
from typing import Any
from urllib.parse import urlsplit

import httpx
from deerflow.community.provider_credentials import redact_secret, resolve_api_key
from deerflow.community.search_max_results import coerce_max_results
from deerflow.community.search_time_range import SearchTimeRange
from deerflow.community.url_safety import safe_public_result_url
from deerflow.config import get_app_config
from langchain.tools import tool

logger = logging.getLogger(__name__)

SEARCH_ENDPOINT = "https://api.search.tinyfish.ai"
FETCH_ENDPOINT = "https://api.fetch.tinyfish.ai"
API_KEY_ENV = "TINYFISH_API_KEY"
CLIENT_NAME = "deerflow"

DEFAULT_MAX_RESULTS = 5
DEFAULT_FETCH_MAX_CHARS = 4096
SEARCH_TIMEOUT_S = 30.0
FETCH_TIMEOUT_S = 60.0
# Leave Fetch room to report a per-URL timeout before our client gives up.
FETCH_PER_URL_TIMEOUT_MS = 50_000
_SERVER_MESSAGE_CHARS = 300

RECENCY_MINUTES_BY_TIME_RANGE: dict[SearchTimeRange, int] = {
    "day": 24 * 60,
    "week": 7 * 24 * 60,
    "month": 30 * 24 * 60,
    "year": 365 * 24 * 60,
}

# Failures an operator or the agent can act on; any other status reports its code.
_STATUS_HINTS = {
    401: f"invalid or missing {API_KEY_ENV}",
    402: "check the TinyFish account",
    429: "rate limited, retry later",
}

_FORMAT_ERROR = "returned an unexpected response format"
_missing_key_warned: set[str] = set()


class _TinyFishError(Exception):
    """A failure whose message is safe to show the agent."""


@cache
def _client_version() -> str:
    try:
        return version("deerflow-extension-tinyfish")
    except PackageNotFoundError:  # pragma: no cover - source checkouts only
        return "unknown"


def _new_client(timeout: float) -> httpx.AsyncClient:
    """Build the HTTPX client; tests replace this with an offline transport."""
    return httpx.AsyncClient(timeout=timeout)


def _tool_settings(tool_name: str) -> tuple[str | None, dict[str, Any]]:
    """Read the key and the tool entry's extra settings in one config read."""
    config = get_app_config().get_tool_config(tool_name)
    extra = dict(config.model_extra or {}) if config is not None else {}
    api_key = resolve_api_key(extra.get("api_key")) or resolve_api_key(os.getenv(API_KEY_ENV))
    return api_key, extra


def _headers(api_key: str) -> dict[str, str]:
    return {
        "X-API-Key": api_key,
        "Accept": "application/json",
        "X-TF-Client-Name": CLIENT_NAME,
        "X-TF-Client-Version": _client_version(),
    }


def _missing_key(tool_name: str) -> str:
    if tool_name not in _missing_key_warned:
        _missing_key_warned.add(tool_name)
        logger.warning("TinyFish %s has no API key; set %s or api_key in config.yaml", tool_name, API_KEY_ENV)
    return f"{API_KEY_ENV} is not configured"


def _server_message(response: httpx.Response) -> str:
    try:
        error = response.json().get("error")
    except Exception:
        return ""
    message = error.get("message") if isinstance(error, dict) else None
    return message.strip()[:_SERVER_MESSAGE_CHARS] if isinstance(message, str) else ""


def _status_error(service: str, response: httpx.Response, api_key: str) -> _TinyFishError:
    status = response.status_code
    logger.error("%s returned HTTP %s", service, status)
    message = f"{service} error: HTTP {status}"
    hint = _STATUS_HINTS.get(status)
    if hint:
        message = f"{message} ({hint})"
    # TinyFish's 4xx text names the bad parameter, so the agent can fix the call.
    detail = _server_message(response) if 400 <= status < 500 and status not in _STATUS_HINTS else ""
    if detail:
        message = f"{message}: {redact_secret(detail, api_key)}"
    return _TinyFishError(message)


async def _request(service: str, api_key: str, timeout: float, method: str, url: str, **kwargs: Any) -> object:
    client = await asyncio.to_thread(_new_client, timeout)
    try:
        async with client:
            response = await client.request(method, url, headers=_headers(api_key), **kwargs)
    except httpx.TimeoutException:
        logger.error("%s timed out", service)
        raise _TinyFishError(f"{service} timed out") from None
    except httpx.HTTPError as exc:
        logger.error("%s request failed: %s", service, type(exc).__name__)
        raise _TinyFishError(f"Could not reach {service}") from None
    if response.status_code >= 400:
        raise _status_error(service, response, api_key)
    try:
        return response.json()
    except ValueError:
        logger.error("%s returned a body that is not JSON", service)
        raise _TinyFishError(f"{service} {_FORMAT_ERROR}") from None


def _response_objects(service: str, data: object, container: str) -> list[dict] | None:
    """Return the object entries of a response container, or None if malformed."""
    if not isinstance(data, dict):
        logger.error("%s returned unexpected payload type: %s", service, type(data).__name__)
        return None
    value = data.get(container)
    if value is None:
        return []
    if not isinstance(value, list):
        logger.error("%s returned unexpected '%s' payload type: %s", service, container, type(value).__name__)
        return None
    objects = [item for item in value if isinstance(item, dict)]
    if value and not objects:
        logger.error("%s returned '%s' with no usable result objects", service, container)
        return None
    return objects


def _domain_list(value: object) -> str | None:
    """Join a configured domain list for TinyFish; absent or empty means no filter."""
    if value is None:
        return None
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, (list, tuple)):
        raise _TinyFishError("include_domains and exclude_domains must be lists of domains")
    domains = [item.strip() for item in value if isinstance(item, str) and item.strip()]
    return ",".join(domains) or None


def _text(value: object) -> str:
    return value if isinstance(value, str) else ""


def _search_error(message: str, query: str) -> str:
    return json.dumps({"error": message, "query": query}, ensure_ascii=False)


@tool("web_search", parse_docstring=True)
async def web_search_tool(query: str, max_results: int | None = None, time_range: SearchTimeRange | None = None) -> str:
    """Search the web with TinyFish Search.

    Args:
        query: Search keywords or a natural-language question. Be specific for better results.
        max_results: Maximum number of results to return. If omitted, uses the configured value (default 5).
        time_range: Optional relative publication/update window. Use only when the request requires recent results.
    """
    service = "TinyFish Search"
    api_key, extra = await asyncio.to_thread(_tool_settings, "web_search")
    if not api_key:
        return _search_error(_missing_key("web_search"), query)
    if max_results is None:
        max_results = extra.get("max_results", DEFAULT_MAX_RESULTS)
    count = coerce_max_results(max_results, provider=service, logger=logger, default=DEFAULT_MAX_RESULTS)

    params: dict[str, object] = {"query": query}
    try:
        for key in ("include_domains", "exclude_domains"):
            joined = _domain_list(extra.get(key))
            if joined:
                params[key] = joined
        if time_range is not None:
            params["recency_minutes"] = RECENCY_MINUTES_BY_TIME_RANGE[time_range]
        data = await _request(service, api_key, SEARCH_TIMEOUT_S, "GET", SEARCH_ENDPOINT, params=params)
    except _TinyFishError as exc:
        return _search_error(str(exc), query)

    results = _response_objects(service, data, "results")
    if results is None:
        return _search_error(f"{service} {_FORMAT_ERROR}", query)
    if not results:
        return _search_error("No results found", query)
    normalized = [
        {
            "title": _text(result.get("title")),
            "url": safe_public_result_url(result.get("url")),
            "snippet": _text(result.get("snippet")),
        }
        for result in results[:count]
    ]
    return json.dumps(normalized, indent=2, ensure_ascii=False)


def _fetch_max_chars(extra: dict[str, Any]) -> int:
    return coerce_max_results(
        extra.get("max_chars", DEFAULT_FETCH_MAX_CHARS),
        provider="TinyFish Fetch max_chars",
        logger=logger,
        default=DEFAULT_FETCH_MAX_CHARS,
    )


def _describe_fetch_error(item: dict) -> str:
    code = item.get("error")
    message = code if isinstance(code, str) and code else "unknown_error"
    status = item.get("status")
    if isinstance(status, int) and not isinstance(status, bool):
        message = f"{message} (HTTP {status})"
    return message


@tool("web_fetch", parse_docstring=True)
async def web_fetch_tool(url: str) -> str:
    """Fetch the contents of a web page at a given URL with TinyFish Fetch, as markdown.
    Only fetch EXACT URLs that have been provided directly by the user or have been returned in results from the web_search and web_fetch tools.
    This tool can NOT access content that requires authentication, such as private Google Docs or pages behind login walls.
    Do NOT add www. to URLs that do NOT have them.
    URLs must include the schema: https://example.com is a valid URL while example.com is an invalid URL.

    Args:
        url: The URL to fetch the contents of.
    """
    service = "TinyFish Fetch"
    parts = urlsplit(url.strip())
    if parts.scheme not in {"http", "https"} or not parts.netloc:
        return "Error: URL must be an absolute http:// or https:// URL"
    api_key, extra = await asyncio.to_thread(_tool_settings, "web_fetch")
    if not api_key:
        return f"Error: {_missing_key('web_fetch')}"

    body = {"urls": [url.strip()], "format": "markdown", "per_url_timeout_ms": FETCH_PER_URL_TIMEOUT_MS}
    try:
        data = await _request(service, api_key, FETCH_TIMEOUT_S, "POST", FETCH_ENDPOINT, json=body)
    except _TinyFishError as exc:
        return f"Error: {exc}"

    # Fetch reports a page it could not read in errors[] with HTTP 200.
    errors = _response_objects(service, data, "errors")
    if errors is None:
        return f"Error: {service} {_FORMAT_ERROR}"
    if errors:
        return f"Error: {service} could not read the page: {_describe_fetch_error(errors[0])}"
    results = _response_objects(service, data, "results")
    if results is None:
        return f"Error: {service} {_FORMAT_ERROR}"
    if not results:
        return "Error: No results found"

    result = results[0]
    title = _text(result.get("title")) or _text(result.get("final_url")) or _text(result.get("url")) or url
    text = result.get("text")
    if text is None:
        text = ""
    elif not isinstance(text, str):
        text = json.dumps(text, ensure_ascii=False) if isinstance(text, (dict, list)) else str(text)
    return f"# {title}\n\n{text[: _fetch_max_chars(extra)]}"


__all__ = ["web_fetch_tool", "web_search_tool"]
