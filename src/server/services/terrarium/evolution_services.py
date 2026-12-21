"""
진화 엔진 · AST 검증 · 격리 샌드박스 관련 Service
"""

import importlib
import importlib.util
import re
import sys
import uuid
from pathlib import Path
from typing import Any

from fastmcp import FastMCP

from server.core._access_types import Permission
from server.core.config import Settings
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
    strip_generated_wrapper,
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
        self._settings = settings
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
        sandbox_dir = self._settings.sandbox_path.joinpath(*rel_path)
        sandbox_dir.mkdir(parents=True, exist_ok=True)
        return sandbox_dir / f"{draft_id}.json"

    async def _check_name_collision(
        self,
        tool_name: str,
        owner_scope: str | None,
        spec_map: dict[str, PrimitiveSpec],
    ) -> ToolRecord | None:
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

        return existing_record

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
        existing_record = await self._check_name_collision(
            tool_name, owner_scope, spec_map
        )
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

        is_live_update = (
            existing_record is not None
            and existing_record.status == "promoted"
            and existing_record.owner_scope == owner_scope
        )

        # DB에 staged 상태로 등록 (tools_fts 미반영)
        # 단, 이미 운영중인 도구는 재승격 전까지 기존 상태 유지
        if not is_live_update:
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

        # verify_draft() 내부: DB 상태 동기화 전 동일 가드 적용
        existing_record = await self._tool_repo.get_record(draft.tool_name)
        is_live_update = (
            existing_record is not None
            and existing_record.status == "promoted"
            and existing_record.owner_scope == draft.owner_scope
        )

        # ToolRepository의 ToolStatus('staged'|'verified'|'promoted'|'deprecated')에 맞춰 동기화
        if not is_live_update:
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
        target_dir = ensure_package_chain(self._settings.gen_tool_path, rel_path)
        module_file = target_dir / f"{draft.tool_name}.py"

        module_source = render_decorated_module(draft)

        module_name = ".".join(
            (self._generated_module_prefix, *rel_path, draft.tool_name)
        )

        # 이전 버전이 존재할 경우, 이전 버전 백업
        spec_key = f"tool:{draft.tool_name}"

        prev_source = (
            module_file.read_text(encoding="utf-8") if module_file.exists() else None
        )
        prev_module = sys.modules.get(module_name)
        prev_spec = spec_map.get(spec_key)

        # 같은 초 내 연속 승격 시 이전 바이트 코드 캐시를 읽지 않게 캐시 무효화
        importlib.invalidate_caches()
        module_file.write_text(module_source, encoding="utf-8")

        try:
            self._load_and_register_module(
                module_name, module_file, draft.tool_name, spec_map
            )
        except Exception:
            # 디스크 파일 원복
            if prev_source is None:
                module_file.unlink(missing_ok=True)
            else:
                module_file.write_text(prev_source, encoding="utf-8")

            # sys.modules 원복
            if prev_module is None:
                sys.modules.pop(module_name, None)
            else:
                sys.modules[module_name] = prev_module

            # spec_map 원복
            if prev_spec is None:
                spec_map.pop(spec_key, None)
            else:
                spec_map[spec_key] = prev_spec
            raise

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

    async def get_tool_source(
        self, ctx: AccessContext, tool_name: str
    ) -> dict[str, Any]:
        """수정 전 현재 스코프 소유 generated 도구의 원본 코드 및 메타데이터 조회"""
        record = await self._tool_repo.get_record(tool_name)
        if record is None or record.status == "deprecated":
            raise ValueError(f"도구 '{tool_name}'을(를) 찾을 수 없습니다.")

        # 보안 경계: 코어 서버 도구 소스 노출 차단
        if record.toolset != "generated":
            raise ToolSecurityError(
                f"코어 도구 '{tool_name}'의 소스는 조회/수정할 수 없습니다."
            )

        # 보안 경계: 타 소유 스코프 도구 조회 차단 (수정 목적으로 동일 owner_scope로 제한)
        if record.owner_scope != ctx.default_write_scope:
            raise PermissionError(
                f"'{tool_name}'은(는) 현재 소유 스코프의 도구가 아니므로 조회/수정할 수 없습니다."
            )

        if record.status != "promoted":
            raise ToolSecurityError(
                f"'{tool_name}'은(는) 아직 승격 전 상태({record.status})입니다."
            )

        rel_paths = scope_to_rel_path(record.owner_scope)
        gen_root = self._settings.gen_tool_path.resolve()
        module_file = ((gen_root.joinpath(*rel_paths)) / f"{record.name}.py").resolve()
        if not module_file.is_relative_to(gen_root) or not module_file.is_file():
            raise FileNotFoundError(f"도구 모듈 파일을 찾을 수 없습니다. '{tool_name}'")

        raw_source = module_file.read_text(encoding="utf-8")
        return {
            "tool_name": record.name,
            "description": record.description,
            "required_permissions": list(record.permissions),
            "owner_scope": record.owner_scope,
            "code": strip_generated_wrapper(raw_source, record.name),
        }
