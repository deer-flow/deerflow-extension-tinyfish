import asyncio
import logging

import httpx
import pytest
from conftest import API_KEY

from deerflow_extension_tinyfish.tools import FETCH_ENDPOINT, web_fetch_tool

URL = "https://example.com/page"
PAGE = {"url": URL, "final_url": URL, "title": "Example", "text": "# Example\n\nBody text.", "format": "markdown"}


def fetch(url=URL):
    return asyncio.run(web_fetch_tool.ainvoke({"url": url}))


def test_returns_markdown_under_the_title(offline):
    offline.body = {"results": [PAGE], "errors": []}
    assert fetch() == "# Example\n\n# Example\n\nBody text."
    request = offline.requests[-1]
    assert request.method == "POST"
    assert str(request.url).rstrip("/") == FETCH_ENDPOINT
    assert request.headers["X-API-Key"] == API_KEY
    assert request.headers["X-TF-Client-Name"] == "deerflow"
    assert offline.last_json == {"urls": [URL], "format": "markdown", "per_url_timeout_ms": 50000}


def test_text_is_truncated_to_configured_max_chars(offline, config):
    offline.body = {"results": [{**PAGE, "text": "x" * 10_000}], "errors": []}
    assert len(fetch()) == len("# Example\n\n") + 4096
    config["web_fetch"]["max_chars"] = 100
    assert fetch().endswith("\n\n" + "x" * 100)


def test_title_falls_back_to_the_final_url(offline):
    offline.body = {"results": [{**PAGE, "title": None, "final_url": "https://example.com/final"}], "errors": []}
    assert fetch().startswith("# https://example.com/final\n\n")


def test_null_text_is_empty(offline):
    offline.body = {"results": [{**PAGE, "text": None}]}
    assert fetch() == "# Example\n\n"


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        ({"url": URL, "error": "bot_blocked"}, "Error: TinyFish Fetch could not read the page: bot_blocked"),
        ({"url": URL, "error": "page_not_found", "status": 404}, "Error: TinyFish Fetch could not read the page: page_not_found (HTTP 404)"),
        ({"url": URL}, "Error: TinyFish Fetch could not read the page: unknown_error"),
    ],
)
def test_per_url_errors_become_tool_errors(offline, error, expected):
    offline.body = {"results": [], "errors": [error], "request_id": "r1"}
    assert fetch() == expected


@pytest.mark.parametrize("url", ["example.com", "ftp://example.com/x", "file:///etc/passwd", "https://"])
def test_rejects_urls_that_are_not_absolute_http(offline, url):
    assert fetch(url).startswith("Error: URL must be")
    assert offline.requests == []


@pytest.mark.parametrize("body", [[], {"errors": {}}, {"errors": [], "results": "x"}, {"results": [1]}])
def test_malformed_payloads_are_format_errors(offline, body, caplog):
    offline.body = body
    with caplog.at_level(logging.ERROR):
        assert fetch() == "Error: TinyFish Fetch returned an unexpected response format"
    assert URL not in caplog.text


def test_no_results(offline):
    offline.body = {"results": [], "errors": []}
    assert fetch() == "Error: No results found"


def test_missing_key(offline, config):
    config["web_fetch"] = {}
    assert fetch() == "Error: TINYFISH_API_KEY is not configured"
    assert offline.requests == []


def test_fetch_reads_its_own_tool_entry(offline, config):
    offline.body = {"results": [PAGE]}
    config["web_search"] = {}
    config["web_fetch"] = {"api_key": "fetch-key"}
    fetch()
    assert offline.requests[-1].headers["X-API-Key"] == "fetch-key"


def test_payment_required_hint(offline):
    offline.status = 402
    offline.body = {"error": {"message": "top up"}}
    assert fetch() == "Error: TinyFish Fetch error: HTTP 402 (check the TinyFish account)"


def test_network_failure_does_not_log_the_url(offline, caplog):
    offline.error = httpx.ConnectError(f"failed {URL}")
    with caplog.at_level(logging.ERROR):
        assert fetch() == "Error: Could not reach TinyFish Fetch"
    assert URL not in caplog.text
