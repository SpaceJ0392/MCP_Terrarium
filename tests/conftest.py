import sys
from collections.abc import AsyncIterator, Iterator
from pathlib import Path

import pytest

from server.core.config import Settings, get_settings
from server.repositories.tool_repository import ToolRepository
from tests.helper import (
    FakeRequest,
    HttpEnvConfigurator,
    raise_no_http_request,
    set_socket_ip,
)


@pytest.fixture(autouse=True)
def clear_settings_cache() -> Iterator[None]:
    """테스트 간 lru_cache 된 Setting 상태 오염 방지"""
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture
async def repo() -> AsyncIterator[ToolRepository]:
    """테스트마다 독립된 인메모리 SQLite + FTS5 레지스트리 제공"""
    settings = Settings(tool_db_path=Path(":memory:"))
    repository = ToolRepository(settings)
    await repository.startup()
    try:
        yield repository
    finally:
        await repository.shutdown()


@pytest.fixture
def configure_http_env(monkeypatch: pytest.MonkeyPatch) -> HttpEnvConfigurator:
    """테스트별로 Settings와 HTTP 요청 헤더를 주입하는 헬퍼 픽스처"""

    def _apply(
        *,
        settings: Settings,
        headers: dict[str, str] | None = None,
        socket_ip: str | None = None,
    ) -> None:
        raw_headers = headers or {}
        monkeypatch.setattr("server.core.config.get_settings", lambda: settings)
        monkeypatch.setattr("server.core.context.get_settings", lambda: settings)
        monkeypatch.setattr("server.core.lifespans.get_settings", lambda: settings)
        monkeypatch.setattr("server.core.middware.get_settings", lambda: settings)

        monkeypatch.setattr(
            "server.core.middware.get_http_headers", lambda: raw_headers
        )
        monkeypatch.setattr("server.core.context.get_http_headers", lambda: raw_headers)

        monkeypatch.setattr(
            "server.core.context.get_http_request",
            (
                raise_no_http_request
                if socket_ip is None
                else lambda: FakeRequest(socket_ip)
            ),
        )

    return _apply


@pytest.fixture
def test_settings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[Settings]:

    settings = Settings(
        mcp_transport="http",
        client_api_keys={"test-keys": "test_app"},
        allow_anonymous_clients=True,
        trust_proxy_headers=False,
        anonymous_permissions=(
            "general:read",
            "terrarium:read",
            "terrarium:write",
            "terrarium:execute",
            "generated:read",
            "generated:execute",
        ),
        tool_db_path=tmp_path / "test.db",
        sandbox_path=tmp_path / "sandbox",
        gen_tool_path=tmp_path / "generated",
    )

    monkeypatch.setattr("server.core.lifespans.get_settings", lambda: settings)
    monkeypatch.setattr("server.core.context.get_settings", lambda: settings)
    monkeypatch.setattr("server.core.middware.get_settings", lambda: settings)
    set_socket_ip(
        monkeypatch, "203.0.113.10"
    )  # 기본 소켓 IP (필요한 테스트에서 덮어씀)

    before_moudles = set(sys.modules)
    try:
        yield settings
    finally:
        for mod in set(sys.modules) - before_moudles:
            if mod.startswith("server.primitives.tools.generated"):
                sys.modules.pop(mod, None)
