import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError
from mcp_types import TextResourceContents

from server.core.context import TenantContext
from server.server import build_mcp_server


async def test_tools_registration_and_execution() -> None:
    """tools 등록 및 실행 테스트"""

    mcp = build_mcp_server()

    # 메모리 상에서 MCP 세션 연결 (initialize -> tools/list -> tools/call)
    async with Client(mcp) as client:
        tools = await client.list_tools()
        tool_names = {t.name for t in tools}
        assert "get_now" in tool_names

        result = await client.call_tool("get_now", {"timezone": "Asia/Seoul"})
        assert not result.is_error


async def test_permission_denied_for_unauthorized_tenant(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """권한 테스트"""

    mcp = build_mcp_server()
    restricted_tenant = TenantContext(
        tenant_id="t_9999", user_id="guest", permissions=frozenset({"none"})
    )
    # get_tenant_context를 참조하는 모듈의 심볼을 테스트 동안만 교체
    monkeypatch.setattr(
        "server.core.middleware.get_tenant_context", lambda: restricted_tenant
    )
    monkeypatch.setattr(
        "server.core.decorator.get_tenant_context", lambda: restricted_tenant
    )

    async with Client(mcp) as client:
        with pytest.raises(ToolError, match="권한"):
            await client.call_tool("")


async def test_get_agent_md() -> None:
    """Agent.md 파일 Import 테스트"""
    mcp = build_mcp_server()

    async with Client(mcp) as client:
        # 등록된 리소스 목록(resources/list) 확인
        resources = await client.list_resources()
        uris = {str(r.uri) for r in resources}
        assert "terrarium://rules/agents" in uris

        # 리소스 본문 읽기(resources/read)
        result = await client.read_resource("terrarium://rules/agents")
        assert len(result) == 1
        assert isinstance(result[0], TextResourceContents)
        assert "AGENTS.md" in result[0].text
