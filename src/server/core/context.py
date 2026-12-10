"""
[미드웨어] - 테넌트 관리용 루프
"""

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Self

from server.core.constants import DEV_DEFAULT_TENANT_ID, DEV_DEFAULT_USER_ID
from server.core.decorator import PrimitiveSpec


@dataclass(frozen=True)
class TenantContext:
    """요청 수명주기 동안 유지되는 테넌트 및 인증/권한 컨텍스트"""

    user_id: str
    tenant_id: str | None = None  # 개인 사용자(B2C)나 미소속 요청은 None 허용
    permissions: frozenset[str] = field(default_factory=frozenset[str])
    active_toolsets: frozenset[str] | None = None  # None이면 모든 툴셋 허용
    access_token: str | None = None

    def require_tenant_id(self) -> str:
        """테넌트 격리가 필수인 서비스 로직 진입 시, non-null tenant_id 보장"""
        if not self.tenant_id:
            raise PermissionError(
                "이 작업 수행 시, 소설 테넌트(tenant_id)가 필요합니다."
            )
        return self.tenant_id

    def has_permissions(self, required: Sequence[str]) -> bool:
        """필요한 권한 목록을 모두 보유했는지 검사 ('*' 보유 시, 전체 허용)"""
        if not required or "*" in self.permissions:
            return True
        return set(required).issubset(self.permissions)

    def check_access(self, spec: PrimitiveSpec) -> None:
        """호출/조회 직전에 테넌트 유효성, 소유권, 활성 툴셋, 기능 권한 일괄 검증"""
        # 테넌트 소유권 검증
        if spec.tenant_id is not None and spec.tenant_id != self.tenant_id:
            raise PermissionError(
                f"{spec.name}은 다른 테넌트 전용 항목으로 요청이 차단되었습니다."
            )

        # 활성 툴셋 검증
        if (
            spec.kind == "tool"
            and self.active_toolsets is not None
            and spec.toolset not in self.active_toolsets
        ):
            raise PermissionError(
                f"'{spec.name}'은(는) 현재 비활성화된 툴셋('{spec.toolset}')에 속해 있습니다."
            )

        # 권한 검증
        if not self.has_permissions(spec.permissions):
            raise PermissionError(
                f"'{spec.name}' 실행/조회 권한이 없습니다. (필요 권한: {', '.join(spec.permissions)})"
            )

    def can_access(self, spec: PrimitiveSpec) -> bool:
        """목록 필터링용 boolean 판정"""
        try:
            self.check_access(spec)
            return True
        except PermissionError:
            return False

    @classmethod
    def dev_default(cls) -> Self:
        """로컬 stdio 개발 및 Inspector 검증용 기본 컨텍스트"""
        return cls(
            tenant_id=DEV_DEFAULT_TENANT_ID,
            user_id=DEV_DEFAULT_USER_ID,
            permissions=frozenset({"*"}),
            access_token=None,
        )
