import asyncio
import json
import logging

import httpx
import pytest
from conftest import API_KEY

from deerflow_extension_tinyfish import tools
from deerflow_extension_tinyfish.tools import SEARCH_ENDPOINT, web_search_tool

BODY = {
    "query": "deerflow",
    "page": 0,
    "total_results": 3,
    "results": [
        {"position": 1, "site_name": "a.example", "title": "A", "snippet": "first", "url": "https://a.example/1"},
        {"position": 2, "site_name": "b.example", "title": "B", "snippet": "second", "url": "https://b.example/2"},
        {"position": 3, "site_name": "c.example", "title": "C", "snippet": "third", "url": "https://c.example/3"},
    ],
}


SECRET_QUERY = "needle-query-7f3a"


def search(**arguments):
    return json.loads(asyncio.run(web_search_tool.ainvoke({"query": "deerflow", **arguments})))


def test_sends_query_key_and_client_name(offline):
    offline.body = BODY
    assert search()[0] == {"title": "A", "url": "https://a.example/1", "snippet": "first"}
    request = offline.requests[-1]
    assert request.method == "GET"
    assert str(request.url).startswith(SEARCH_ENDPOINT)
    assert dict(request.url.params) == {"query": "deerflow"}
    assert request.headers["X-API-Key"] == API_KEY
    assert request.headers["X-TF-Client-Name"] == "deerflow"


def test_max_results_trims_and_config_supplies_the_default(offline, config):
    offline.body = BODY
    assert len(search(max_results=2)) == 2
    config["web_search"]["max_results"] = 1
    assert len(search()) == 1
    assert len(search(max_results=3)) == 3


def test_invalid_max_results_falls_back_to_default(offline, config):
    offline.body = BODY
    config["web_search"]["max_results"] = True
    assert len(search()) == 3


@pytest.mark.parametrize(("time_range", "minutes"), [("day", 1440), ("week", 10080), ("month", 43200), ("year", 525600)])
def test_time_range_maps_to_recency_minutes(offline, time_range, minutes):
    offline.body = BODY
    search(time_range=time_range)
    assert offline.requests[-1].url.params["recency_minutes"] == str(minutes)


def test_domain_filters_come_from_config_only(offline, config):
    offline.body = BODY
    config["web_search"].update(include_domains=["docs.python.org", " arxiv.org "], exclude_domains=[])
    search()
    params = offline.requests[-1].url.params
    assert params["include_domains"] == "docs.python.org,arxiv.org"
    assert "exclude_domains" not in params


def test_malformed_domain_filter_is_reported(offline, config):
    config["web_search"]["exclude_domains"] = {"a": 1}
    assert "must be lists" in search()["error"]
    assert offline.requests == []


def test_env_key_is_used_when_config_has_none(offline, config, monkeypatch):
    offline.body = BODY
    config["web_search"] = {}
    monkeypatch.setenv(tools.API_KEY_ENV, " env-key ")
    search()
    assert offline.requests[-1].headers["X-API-Key"] == "env-key"


def test_missing_key_is_an_error_without_a_request(offline, config):
    config["web_search"] = {"api_key": "  "}
    assert search() == {"error": "TINYFISH_API_KEY is not configured", "query": "deerflow"}
    assert offline.requests == []


def test_unsafe_result_urls_are_blanked(offline):
    offline.body = {"results": [{"title": "Local", "snippet": "x", "url": "http://127.0.0.1/admin"}]}
    assert search()[0]["url"] == ""


def test_null_fields_normalize_to_empty_text(offline):
    offline.body = {"results": [{"title": None, "url": None}]}
    assert search() == [{"title": "", "url": "", "snippet": ""}]


def test_non_object_entries_are_skipped(offline):
    offline.body = {"results": ["junk", BODY["results"][1]]}
    assert [item["title"] for item in search()] == ["B"]


@pytest.mark.parametrize("body", [[], {"results": {}}, {"results": "x"}, {"results": [1, 2]}])
def test_malformed_payloads_are_format_errors(offline, body, caplog):
    offline.body = body
    with caplog.at_level(logging.ERROR):
        assert "unexpected response format" in search(query=SECRET_QUERY)["error"]
    assert SECRET_QUERY not in caplog.text


@pytest.mark.parametrize("body", [{}, {"results": None}, {"results": []}])
def test_empty_results(offline, body):
    offline.body = body
    assert search()["error"] == "No results found"


def test_body_that_is_not_json(offline):
    offline.raw = b"<html>"
    assert "unexpected response format" in search()["error"]


@pytest.mark.parametrize(
    ("status", "hint"),
    [(401, "invalid or missing TINYFISH_API_KEY"), (402, "check the TinyFish account"), (429, "retry later"), (500, "HTTP 500")],
)
def test_http_errors_carry_hints(offline, status, hint):
    offline.status = status
    offline.body = {"error": {"message": "nope"}}
    assert hint in search()["error"]


def test_validation_message_is_passed_on_with_the_key_redacted(offline):
    offline.status = 400
    offline.body = {"error": {"message": f"recency_minutes is invalid for {API_KEY}"}}
    error = search()["error"]
    assert "recency_minutes is invalid" in error
    assert API_KEY not in error


def test_network_failures_never_leak_the_query(offline, caplog):
    offline.error = httpx.ConnectError(f"boom {SECRET_QUERY}")
    with caplog.at_level(logging.ERROR):
        assert search(query=SECRET_QUERY)["error"] == "Could not reach TinyFish Search"
    assert SECRET_QUERY not in caplog.text
    assert API_KEY not in caplog.text


def test_timeout(offline):
    offline.error = httpx.ReadTimeout("slow")
    assert search()["error"] == "TinyFish Search timed out"
