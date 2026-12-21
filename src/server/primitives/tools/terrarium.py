import json
from typing import Annotated, Any

from fastmcp.dependencies import Depends
from fastmcp.server.dependencies import get_context
from mcp.types import TextContent

from server.core._access_types import Permission
from server.core.container import resolve_bean
from server.core.decorator import tool
from server.core.lifespans import AccessDep, SpecMapDep
from server.repositories.tool_repository import ToolRepository
from server.services.terrarium.evolution_services import EvolutionService
from server.services.terrarium.evolution_types import TestCaseInput

ToolRepoDep = Annotated[ToolRepository, Depends(resolve_bean(ToolRepository))]
EvoServiceDep = Annotated[EvolutionService, Depends(resolve_bean(EvolutionService))]


@tool(toolset="terrarium")
async def search_tools(
    query: str, access: AccessDep, tool_repo: ToolRepoDep, limit: int = 5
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


@tool(permissions=("terrarium:write",), toolset="terrarium")
async def stage_tool_draft(
    tool_name: str,
    description: str,
    code: str,
    access: AccessDep,
    service: EvoServiceDep,
    specmap: SpecMapDep,
    test_cases: list[dict[str, Any]] | None = None,
    required_permissions: list[Permission] | None = None,
) -> dict[str, Any]:
    """새 도구 초안을 AST 보안 검증 후, 현재 소유 스코프의 sandbox에 등록합니다.

    Args:
        tool_name (str): 생성한 도구 이름 (함수 명)
        description (str): 생성한 도구의 명세 (함수의 개괄적 기능 설명)
        code (str): 생성한 도구의 코드 (함수 자체)
        test_cases (list[dict[str, Any]]): 생성한 도구의 테스트 케이스
        required_permissions (list[Permission]): 생성된 도구를 사용하기 위해 필요한 권한
    """

    parsed_cases = [TestCaseInput.model_validate(c) for c in (test_cases or [])]
    perms: tuple[Permission, ...] = (
        tuple(required_permissions) if required_permissions else ()
    )

    draft = await service.stage_draft(
        ctx=access,
        spec_map=specmap,
        tool_name=tool_name,
        description=description,
        code=code,
        test_cases=parsed_cases,
        required_permissions=perms,
    )

    return {
        "draft_id": draft.draft_id,
        "tool_name": draft.tool_name,
        "owner_scope": draft.owner_scope,
        "status": draft.status,
        "source_hash": draft.source_hash,
    }


@tool(permissions=("terrarium:execute",), toolset="terrarium")
async def verify_tool_sandbox(
    draft_id: str,
    access: AccessDep,
    service: EvoServiceDep,
    timeout_sec: float = 5.0,
) -> dict[str, Any]:
    """현재 소유 스코프의 도구 초안을 격리 서브 프로세스(-I -S)에서 테스트합니다.

    Args:
        draft_id (str): 생성한 도구의 이름 (함수 명)
        timeout_sec (float): 생성한 도구의 실행 테스트 타임아웃 (최대 0.5)
    """
    clamped_timeout = max(5.0, min(timeout_sec, 0.5))
    draft = await service.verify_draft(
        ctx=access, draft_id=draft_id, timeout_sec=clamped_timeout
    )

    return {
        "draft_id": draft.draft_id,
        "tool_name": draft.tool_name,
        "owner_scope": draft.owner_scope,
        "status": draft.status,
        "report": draft.report.model_dump() if draft.report else None,
    }


@tool(permissions=("terrarium:write",), toolset="terrarium")
async def promote_tool(
    draft_id: str, access: AccessDep, service: EvoServiceDep, specmap: SpecMapDep
) -> dict[str, Any]:
    """샌드박스 검증('verified')가 끝난 도구를 generated/ 계층에 @tool 모듈로 승격.등록합니다.

    Args:
        draft_id (str): 등록할 도구의 index
    """

    record = await service.promote_draft(
        ctx=access, draft_id=draft_id, spec_map=specmap
    )

    return {
        "tool_name": record.tool_name,
        "toolset": "generated",
        "owner_scope": record.owner_scope,
        "module_path": record.module_path,
        "required_permissions": record.required_permissions,
        "promoted_at": record.prmoted_at,
    }


@tool(permissions=("terrarium:read",), toolset="terrarium")
async def get_tool_source(
    tool_name: str, access: AccessDep, service: EvoServiceDep
) -> dict[str, Any]:
    """기존 Generated 도구의 원본 코드와 메타데이터를 조회합니다.

    Args:
        tool_name (str): 탐색한 도구의 이름
    """

    return await service.get_tool_source(ctx=access, tool_name=tool_name)
