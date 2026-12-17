"""
진화 엔진 · AST 검증 · 격리 샌드박스 관련 Service
"""

import re
import uuid
from pathlib import Path

from fastmcp import FastMCP

from server.core._access_types import Permission
from server.core.config import get_settings
from server.core.constants import ALLOWED_PERMISSIONS
from server.core.context import AccessContext
from server.core.decorator import PrimitiveSpec, scope_to_rel_path
from server.services.terrarium.evolution_types import (
    TestCaseInput,
    ToolDraft,
    ToolSecurityError,
)
from server.services.terrarium.evolution_utils import compute_hash, validate_tool_ast


class EvolutionService:
    """sanbox_dir, generated_tools_dir 기반 도구 초안 -> 검증 -> 승격 오케스트레이터"""

    def __init__(self) -> None:
        self._mcp: FastMCP | None = None
        self._generated_module_prefix = "server.primitives.tools.generated"

    def bind_server(
        self,
        mcp: FastMCP,
        *,
        generated_module_prefix: str = "server.primitives.tools.generated",
    ) -> None:
        """진화 기능 mcp 서버 바인딩"""
        self._mcp = mcp
        self._generated_module_prefix = generated_module_prefix

    def _draft_file(self, owner_scope: str | None, draft_id: str) -> Path:
        """샌드박스 루트에 draft 디렉터리 생성 및 경로 반환"""
        if not re.match(r"^draft_[a-f0-9]{12}$", draft_id):
            raise ValueError(f"유효하지 않은 draft_id 형식입니다: '{draft_id}'")

        rel_path = scope_to_rel_path(owner_scope)
        sandbox_dir = get_settings().sandbox_path.joinpath(*rel_path)
        sandbox_dir.mkdir(parents=True, exist_ok=True)
        return sandbox_dir / f"{draft_id}.json"

    def _check_name_collision(
        self,
        tool_name: str,
        owner_scope: str | None,
        spec_map: dict[str, PrimitiveSpec],
    ) -> None:
        """도구 함수 명 충돌 확인"""
        existing = spec_map.get(f"tool:{tool_name}")

        if existing is None:
            return

        if existing.toolset != "generated":
            raise ToolSecurityError(
                f"코어 도구 '{tool_name}'(toolset={existing.toolset})은(는) 사용할 수 없습니다."
            )

        if existing.owner_scope != owner_scope:
            raise ToolSecurityError(
                f"도구 이름 '{tool_name}'은(는) 이미 사용 중입니다."
            )

    def _validate_permissions(
        self, ctx: AccessContext, required_permissions: tuple[Permission, ...]
    ) -> None:
        """적합한 권한 부여 검증"""
        for perm in required_permissions:
            if perm not in ALLOWED_PERMISSIONS:
                raise ToolSecurityError(f'허용되지 않은 권한입니다: "{perm}"')

        if not ctx.has_permissions(required_permissions):
            raise PermissionError(
                f"보유하지 않은 권한({', '.join(required_permissions)})을 요구하는 도구는 생성할 수 없습니다."
            )

    def stage_draft(
        self,
        ctx: AccessContext,
        spec_map: dict[str, PrimitiveSpec],
        tool_name: str,
        description: str,
        code: str,
        test_cases: list[TestCaseInput] | None = None,
        required_permissions: tuple[Permission, ...] = (),
    ) -> ToolDraft:
        """생성된 코드 형식 검증 및 파일 생성. ToolDraft 형식으로 매핑"""
        owner_scope = ctx.default_write_scope
        self._check_name_collision(tool_name, owner_scope, spec_map)
        self._validate_permissions(ctx, required_permissions)
        validate_tool_ast(code, tool_name)

        draft = ToolDraft(
            draft_id=f"draft_{uuid.uuid4().hex[:12]}",
            tool_name=tool_name,
            description=description,
            code=code,
            source_hash=compute_hash(code),
            required_permissions=required_permissions,
            test_cases=test_cases or [],
            owner_scope=owner_scope,
            created_by=ctx.user_id,
        )

        self._draft_file(owner_scope, draft.draft_id).write_text(
            draft.model_dump_json(indent=2), encoding="utf-8"
        )

        return draft

    def load_draft(self, ctx: AccessContext, draft_id: str) -> ToolDraft:
        """Draft 파일 loading"""
        owner_scope = ctx.default_write_scope
        path = self._draft_file(owner_scope, draft_id)

        if not path.exists():
            raise ValueError(f"초안 '{draft_id}'을(를) 찾을 수 없습니다.")

        return ToolDraft.model_validate_json(path.read_text(encoding="utf-8"))

    async def verify_draft(
        self, ctx: AccessContext, draft_id: str, timeout_sec: float = 5.0
    ) -> ToolDraft:
        """Draft 검증"""
        draft = self.load_draft(ctx, draft_id)
