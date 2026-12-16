from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

import httpx
import pytest

from deerflow_extension_tinyfish import tools

API_KEY = "tf_test_key_do_not_leak"


@dataclass
class FakeToolConfig:
    model_extra: dict[str, Any] = field(default_factory=dict)


class FakeAppConfig:
    def __init__(self, entries: dict[str, dict[str, Any]]) -> None:
        self.entries = entries

    def get_tool_config(self, name: str) -> FakeToolConfig | None:
        extra = self.entries.get(name)
        return None if extra is None else FakeToolConfig(dict(extra))


@dataclass
class Offline:
    """Answers every request with one canned response and records it."""

    status: int = 200
    body: Any = None
    raw: bytes | None = None
    error: Exception | None = None
    requests: list[httpx.Request] = field(default_factory=list)

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.error is not None:
            raise self.error
        if self.raw is not None:
            return httpx.Response(self.status, content=self.raw)
        return httpx.Response(self.status, json=self.body)

    @property
    def last_json(self) -> Any:
        return json.loads(self.requests[-1].content)


@pytest.fixture
def config(monkeypatch):
    entries: dict[str, dict[str, Any]] = {
        "web_search": {"api_key": API_KEY},
        "web_fetch": {"api_key": API_KEY},
    }
    monkeypatch.setattr(tools, "get_app_config", lambda: FakeAppConfig(entries))
    monkeypatch.delenv(tools.API_KEY_ENV, raising=False)
    tools._missing_key_warned.clear()
    return entries


@pytest.fixture
def offline(monkeypatch, config):
    transport = Offline()
    # Only the provider's factory changes; the real AsyncClient still runs.
    monkeypatch.setattr(tools, "_new_client", lambda timeout: httpx.AsyncClient(timeout=timeout, transport=httpx.MockTransport(transport.handle)))
    return transport
