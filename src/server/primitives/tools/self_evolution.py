import json

from server.core.decorator import tool
from server.core.lifespans import AccessDep
from server.repositories.tool_repository import tool_repository


@tool(permissions=("terrarium:read",), toolset="terrarium")
async def search_tools(query: str, access: AccessDep, limit: int = 5) -> str:
    """현재 스코프와 권한으로 사용할 수 있는 기존 도구를 검색합니다.

    Args:
        query: 찾고자하는 기능 설명 및 핵심 키워드 (예: "환율 조회", "CSV 파싱")
        limit: 반환할 도구의 최대 개수 (1~20, 기본값 5).
    """

    safe_limit = max(1, min(limit, 20))
    records = await tool_repository.search_accessible(query, access, safe_limit)

    if not records:
        return json.dumps(
            {
                "matched_count": 0,
                "tools": [],
                "next_action": "일치하는 도구가 존재하지 않습니다. `stage_tool_draft`로 새 도구 초안을 작성하세요.",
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
            "next_action": "적절한 기존 도구 존재 시, 해당 도구를 호출하세요.",
        },
        ensure_ascii=False,
        indent=2,
    )
