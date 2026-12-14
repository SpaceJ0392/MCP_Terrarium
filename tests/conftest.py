from collections.abc import AsyncIterator, Iterator
from pathlib import Path

import pytest

from server.core.config import get_settings
from server.repositories.tool_repository import ToolRepository


@pytest.fixture(autouse=True)
def clear_settings_cache() -> Iterator[None]:
    """테스트 간 lru_cache 된 Setting 상태 오염 방지"""
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture
async def repo() -> AsyncIterator[ToolRepository]:
    """테스트마다 독립된 인메모리 SQLite + FTS5 레지스트리 제공"""
    repository = ToolRepository(Path(":memory:"))
    await repository.init_schema()
    try:
        yield repository
    finally:
        await repository.dispose()
