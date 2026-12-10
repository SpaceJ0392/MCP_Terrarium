"""
[미드웨어] - 테넌트 관리용 루프
"""

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Self, cast

from fastmcp.server.dependencies import get_access_token

from server.core.config import get_settings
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
            and spec.toolset != "default"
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


def get_tenant_context() -> TenantContext:
    """FastMCP 내장 인증이 검증한 AccessToken에서 테넌트 및 권한 컨텍스트 추출"""
    token = get_access_token()
    if token is None:
        """stdio 용 풀백"""
        if get_settings().mcp_transport == "stdio":
            return TenantContext.dev_default()
        raise PermissionError("인증용 엑세스 토큰이 없습니다.")

    claims: dict[str, Any] = token.claims or {}

    # 사용자 식별자 필수
    if not isinstance((user_id := claims.get("sub")), str) or not user_id.strip():
        raise PermissionError(
            "토큰에 유효한 'sub' 클레임이 없어 요청이 차단되었습니다."
        )

    # 테넌트 식별자 없으면 None
    tenant_id = _extract_non_empty_str(claims.get("tenant_id"))
    # 활성 툴셋 파싱 (미지정시 None -> 전체 툴셋 허용)
    active_toolsets = _extract_str_frozenset(claims.get("toolsets"))

    return TenantContext(
        tenant_id=tenant_id,
        user_id=str(claims["sub"]),
        permissions=frozenset(token.scopes),
        access_token=token.token,
        active_toolsets=active_toolsets,
    )


"""타입 체킹 helper"""


def _extract_non_empty_str(value: Any) -> str | None:
    if isinstance(value, str):
        return value.strip() or None
    if isinstance(value, int) and not isinstance(value, bool):
        return str(value)
    return None


def _extract_str_frozenset(value: Any) -> frozenset[str] | None:
    if not isinstance(value, list):
        return None
    items: list[Any] = cast(list[Any], value)
    return frozenset(t.strip() for t in items if isinstance(t, str) and t.strip())
