import json
from typing import Annotated, Any

from fastmcp.dependencies import Depends
from fastmcp.server.dependencies import get_context
from mcp.types import TextContent

from server.core.container import resolve_bean
from server.core.decorator import tool
from server.core.lifespans import AccessDep, SpecMapDep
from server.repositories.tool_repository import ToolRepository

ToolReoDep = Annotated[ToolRepository, Depends(resolve_bean(ToolRepository))]


@tool(toolset="terrarium")
async def search_tools(
    query: str, access: AccessDep, tool_repo: ToolReoDep, limit: int = 5
) -> str:
    """현재 스코프와 권한으로 사용할 수 있는 기존 도구를 검색합니다.

    Args:
        query: 찾고자하는 기능 설명 및 핵심 키워드 (예: "환율 조회", "CSV 파싱")
        limit: 반환할 도구의 최대 개수 (1~20, 기본값 5).
    """

    safe_limit = max(1, min(limit, 20))
    records = await tool_repo.search_accessible(query, access, safe_limit)

    if not records:
        return json.dumps(
            {
                "matched_count": 0,
                "tools": [],
            },
            ensure_ascii=False,
            indent=2,
        )

    return json.dumps(
        {
            "matched_count": len(records),
            "tools": [
                {
                    "name": r.name,
                    "description": r.description,
                    "toolset": r.toolset,
                    "permissions": list(r.permissions),
                    "scope": r.owner_scope or "global",
                }
                for r in records
            ],
        },
        ensure_ascii=False,
        indent=2,
    )


@tool(toolset="terrarium")
async def execute_tool(
    tool_name: str, arguments: dict[str, Any], access: AccessDep, spec_map: SpecMapDep
) -> Any:
    """지정한 도구 이름과 파라미터로 해당 도구를 실행합니다.

    Args:
        tool_name (str) : 호출할 도구 이름 (함수명)
        arguments (dict[str, Any]) : 호출할 도구에 제공한 파라미터
    """
    spec = spec_map.get(f"tool:{tool_name}")
    if spec is None:
        raise ValueError(f"등록되지 않은 도구입니다: '{tool_name}'")

    # 3계층 스코프 격리 검증
    if spec.owner_scope not in access.visible_scopes:
        raise PermissionError(f"'{tool_name}' 에 대한 접근 권한이 없습니다.")

    # 권한 검증
    if not access.has_permissions(spec.permissions):
        raise PermissionError(f"'{tool_name}' 실행 권한이 없습니다.")

    # FastMCP 레지스트리에서 Tool 인스턴스 조회 후 Depends 자동 주입
    registered_tool = await get_context().fastmcp.get_tool(tool_name)
    if registered_tool is None:
        raise ValueError(f"서버 레지스트리에서 도구를 찾을 수 없습니다 '{tool_name}'")

    tool_result = await registered_tool.run(arguments or {})

    if tool_result.structured_content is not None:
        return tool_result.structured_content

    if len(tool_result.content) == 1 and isinstance(
        tool_result.content[0], TextContent
    ):
        return tool_result.content[0].text

    return [block.model_dump() for block in tool_result.content]
