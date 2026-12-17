"""
진화 엔진 · AST 검증 · 격리 샌드박스 관련 Service
"""

import importlib
import importlib.util
import re
import sys
import uuid
from pathlib import Path

from fastmcp import FastMCP

from server.core._access_types import Permission
from server.core.config import Settings, get_settings
from server.core.constants import ALLOWED_PERMISSIONS
from server.core.container import service
from server.core.context import AccessContext
from server.core.decorator import PrimitiveSpec, register_modules, scope_to_rel_path
from server.repositories.tool_repository import ToolRecord, ToolRepository
from server.services.terrarium.evolution_types import (
    PromotedToolRecord,
    TestCaseInput,
    ToolDraft,
    ToolSecurityError,
)
from server.services.terrarium.evolution_utils import (
    compute_hash,
    ensure_package_chain,
    render_decorated_module,
    run_in_sandbox,
    validate_tool_ast,
)


@service
class EvolutionService:
    """sanbox_dir, generated_tools_dir 기반 도구 초안 -> 검증 -> 승격 오케스트레이터"""

    def __init__(
        self, mcp: FastMCP, tool_repo: ToolRepository, settings: Settings
    ) -> None:
        self._mcp = mcp
        self._tool_repo = tool_repo
        self.__settings = settings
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

    async def _check_name_collision(
        self,
        tool_name: str,
        owner_scope: str | None,
        spec_map: dict[str, PrimitiveSpec],
    ) -> None:
        """도구 함수 명 충돌 확인"""

        # 런타임 등록된 코어·타 스코프 도구 검사
        existing_spec = spec_map.get(f"tool:{tool_name}")

        if existing_spec is None:
            return

        if existing_spec.toolset != "generated":
            raise ToolSecurityError(
                f"코어 도구 '{tool_name}'(toolset={existing_spec.toolset})은(는) 사용할 수 없습니다."
            )

        if existing_spec.owner_scope != owner_scope:
            raise ToolSecurityError(
                f"도구 이름 '{tool_name}'은(는) 이미 사용 중입니다."
            )

        # DB에 staged/verified 상태로 선점된 타 스코프 도구 검사 (spec_map에는 미등록 상태)
        existing_record = await self._tool_repo.get_record(tool_name)
        if existing_record is not None and existing_record.status != "deprecated":
            if existing_record.toolset != "generated":
                raise ToolSecurityError(
                    f"코어 도구 '{tool_name}'은(는) 덮어쓸 수 없습니다."
                )
            if existing_record.owner_scope != owner_scope:
                raise ToolSecurityError(
                    f"도구 이름 '{tool_name}'의 사용 권한이 없습니다."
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

    async def stage_draft(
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
        await self._check_name_collision(tool_name, owner_scope, spec_map)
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

        rel_path = scope_to_rel_path(owner_scope)
        self._draft_file(owner_scope, draft.draft_id).write_text(
            draft.model_dump_json(indent=2), encoding="utf-8"
        )

        # DB에 staged 상태로 등록 (tools_fts 미반영)
        await self._tool_repo.upsert_record(
            ToolRecord(
                name=draft.tool_name,
                description=draft.description,
                toolset="generated",
                permissions=draft.required_permissions,
                owner_scope=draft.owner_scope,
                module_path=f"sandbox/{'/'.join(rel_path)}/{draft.draft_id}.json",
                status="staged",
            )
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

        if compute_hash(draft.code) != draft.source_hash:
            raise ToolSecurityError("초안 코드 해시가 변조되어 검증을 중단합니다.")

        validate_tool_ast(draft.code, draft.tool_name)
        report = await run_in_sandbox(draft, timeout_sec=timeout_sec)

        draft.report = report
        draft.status = "verified" if report.passed else "failed"
        self._draft_file(draft.owner_scope, draft.draft_id).write_text(
            draft.model_dump_json(indent=2), encoding="utf-8"
        )

        # ToolRepository의 ToolStatus('staged'|'verified'|'promoted'|'deprecated')에 맞춰 동기화
        await self._tool_repo.update_status(
            draft.tool_name, "verified" if report.passed else "staged"
        )

        return draft

    async def promote_draft(
        self, ctx: AccessContext, spec_map: dict[str, PrimitiveSpec], draft_id: str
    ) -> PromotedToolRecord:

        draft = self.load_draft(ctx, draft_id)
        if (
            draft.status != "verified"
            or draft.report is None
            or not draft.report.passed
        ):
            raise ToolSecurityError(
                f"샌드박스 검증('verified')을 통과한 초안만 승격할 수 있습니다. (현재 상태: {draft.status})"
            )

        if compute_hash(draft.code) != draft.source_hash:
            raise ToolSecurityError("초안 코드 해시 불일치로 승격이 거부되었습니다.")

        await self._check_name_collision(draft.tool_name, draft.owner_scope, spec_map)
        self._validate_permissions(ctx, draft.required_permissions)
        validate_tool_ast(draft.code, draft.tool_name)

        rel_path = scope_to_rel_path(draft.owner_scope)
        target_dir = ensure_package_chain(get_settings().gen_tool_path, rel_path)
        module_file = target_dir / f"{draft.tool_name}.py"

        module_source = render_decorated_module(draft)
        module_file.write_text(module_source, encoding="utf-8")

        module_name = ".".join(
            (self._generated_module_prefix, *rel_path, draft.tool_name)
        )
        self._load_and_register_module(
            module_name, module_file, draft.tool_name, spec_map
        )

        # 라이브 등록 성공 후 DB upsert + tools_fts 즉시 색인
        await self._tool_repo.upsert_record(
            ToolRecord(
                name=draft.tool_name,
                description=draft.description,
                toolset="generated",
                permissions=draft.required_permissions,
                owner_scope=draft.owner_scope,
                module_path=module_name,
                status="promoted",
            )
        )

        record = PromotedToolRecord(
            tool_name=draft.tool_name,
            description=draft.description,
            module_path=module_name,
            file_path=str(module_file),
            source_hash=draft.source_hash,
            module_hash=compute_hash(module_source),
            required_permissions=draft.required_permissions,
            owner_scope=draft.owner_scope,
            promoted_by=ctx.user_id,
        )

        draft.status = "promoted"
        self._draft_file(draft.owner_scope, draft.draft_id).write_text(
            draft.model_dump_json(indent=2), encoding="utf-8"
        )

        return record

    def _load_and_register_module(
        self,
        module_name: str,
        file_path: Path,
        expected_tool_name: str,
        spec_map: dict[str, PrimitiveSpec],
    ) -> None:
        assert self._mcp is not None

        spec = importlib.util.spec_from_file_location(module_name, file_path)
        if spec is None or spec.loader is None:
            raise ToolSecurityError(f"모듈 스펙을 생성할 수 없습니다: '{file_path}'")

        module = importlib.util.module_from_spec(spec)
        sys.modules[module_name] = module
        spec.loader.exec_module(module)

        key = f"tool:{expected_tool_name}"
        prev_spec = spec_map.get(key)
        register_modules(self._mcp, module, spec_map)
        if spec_map.get(key) is prev_spec:
            raise ToolSecurityError(
                f"승격 모듈 '{module_name}'에서 도구 '{expected_tool_name}'을(를) 등록하지 못했습니다."
            )
