import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError

from server.core.context import AccessContext
from server.repositories.tool_repository import ToolRepository
from server.server import build_mcp_server


async def test_mcp_server_list_and_call_isolation(
    repo: ToolRepository, monkeypatch: pytest.MonkeyPatch
) -> None:
    """권한 없는 요청자는 tools/list에서 도구가 숨겨지고, 직접 call_tool 호출도 정책 오류로 차단된다."""
    monkeypatch.setattr("server.core.lifespans.tool_repository", repo)
    monkeypatch.setattr("server.primitives.tools.self_evolution.tool_repository", repo)

    # 권한이 없는 외부 익명 컨텍스트 고정
    restricted = AccessContext(
        user_id="anonymous",
        client_id="anon_deadbeef1234",
        permissions=frozenset({"general:read"}),  # terrarium:read 권한 없음
    )

    monkeypatch.setattr("server.core.context.get_access_context", lambda: restricted)
    monkeypatch.setattr("server.core.decorator.get_access_context", lambda: restricted)
    monkeypatch.setattr("server.core.middware.get_access_context", lambda: restricted)
    monkeypatch.setattr("server.core.lifespans.get_access_context", lambda: restricted)

    mcp = build_mcp_server()
    async with Client(mcp) as client:
        # AccessControlMiddleware가 search_tools를 목록에서 숨기는지 확인
        tools = await client.list_tools()
        assert "search_tools" not in {t.name for t in tools}

        # 도구 이름 직접 호출도 막는지 확인
        with pytest.raises(ToolError, match="권한"):
            await client.call_tool("search_tools", {"query": "시간"})


async def test_mcp_server_authorized_search_tools(
    repo: ToolRepository, monkeypatch: pytest.MonkeyPatch
) -> None:
    """정상 권한을 가진 요청자는 search_tools를 통해 등록된 도구를 FTS5로 검색할 수 있다."""
    monkeypatch.setattr("server.core.lifespans.tool_repository", repo)
    monkeypatch.setattr("server.primitives.tools.self_evolution.tool_repository", repo)

    dev_ctx = AccessContext.dev_default()
    monkeypatch.setattr("server.core.context.get_access_context", lambda: dev_ctx)
    monkeypatch.setattr("server.core.decorator.get_access_context", lambda: dev_ctx)
    monkeypatch.setattr("server.core.middware.get_access_context", lambda: dev_ctx)
    monkeypatch.setattr("server.core.lifespans.get_access_context", lambda: dev_ctx)

    mcp = build_mcp_server()
    async with Client(mcp) as client:
        tools = await client.list_tools()
        assert "search_tools" in {t.name for t in tools}

        result = await client.call_tool("search_tools", {"query": "search_tools"})
        assert "search_tools" in str(result.data)
