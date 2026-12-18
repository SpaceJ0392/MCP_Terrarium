from collections.abc import AsyncIterator, Iterator
from pathlib import Path

import pytest

from server.core.config import Settings, get_settings
from server.repositories.tool_repository import ToolRepository
from tests.helper import HttpEnvConfigurator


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

    def _apply(*, settings: Settings, headers: dict[str, str] | None = None) -> None:
        raw_headers = headers or {}
        monkeypatch.setattr("server.core.config.get_settings", lambda: settings)
        monkeypatch.setattr("server.core.context.get_settings", lambda: settings)
        monkeypatch.setattr("server.core.lifespans.get_settings", lambda: settings)
        monkeypatch.setattr("server.core.middware.get_settings", lambda: settings)

        monkeypatch.setattr(
            "server.core.middware.get_http_headers", lambda: raw_headers
        )
        monkeypatch.setattr("server.core.context.get_http_headers", lambda: raw_headers)

    return _apply
