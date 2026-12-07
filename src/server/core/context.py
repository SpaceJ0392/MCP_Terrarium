"""
[미드웨어] - 테넌트 관리용 루프
"""

from collections.abc import Generator, Sequence
from contextlib import contextmanager
from contextvars import ContextVar, Token
from dataclasses import dataclass, field
from typing import Self

from server.core.constants import DEV_DEFAULT_TENANT_ID, DEV_DEFAULT_USER_ID


@dataclass(frozen=True)
class TenantContext:
    """요청 수명주기 동안 유지되는 테넌트 및 인증/권한 컨텍스트"""

    tenant_id: str
    user_id: str
    permissions: frozenset[str] = field(default_factory=frozenset[str])
    access_token: str | None = None

    def has_permissions(self, required: Sequence[str]) -> bool:
        """필요한 권한 목록을 모두 보유했는지 검사 ('*' 보유 시, 전체 허용)"""
        if not required or "*" in self.permissions:
            return True
        return set(required).issubset(self.permissions)

    @classmethod
    def dev_default(cls) -> Self:
        """로컬 stdio 개발 및 Inspector 검증용 기본 컨텍스트"""
        return cls(
            tenant_id=DEV_DEFAULT_TENANT_ID,
            user_id=DEV_DEFAULT_USER_ID,
            permissions=frozenset({"*"}),
            access_token=None,
        )


_tenant_context_var: ContextVar[TenantContext | None] = ContextVar(
    "tenant_context", default=None
)


def get_current_tenant() -> TenantContext:
    """현재 비동기 실행 흐름에 바인딩된 TenantContext 반환 (미인증 시 예외)"""
    if (context := _tenant_context_var.get()) is None:
        raise PermissionError("인증된 테넌트 컨텍스트가 존재하지 않습니다.")
    return context


def get_current_tenant_or_none() -> TenantContext | None:
    """컨텍스트가 없어도 예외 없이 None 반환 (출구 httpx 훅 등에서 사용)"""
    return _tenant_context_var.get()


def _set_current_tenant(context: TenantContext) -> Token[TenantContext | None]:
    return _tenant_context_var.set(context)


def _reset_current_tenant(token: Token[TenantContext | None]) -> None:
    _tenant_context_var.reset(token)


@contextmanager
def use_tenant_context(context: TenantContext) -> Generator[TenantContext]:
    """요청 진입 시 컨텍스트를 주입, 종료 시 반드시 원복하는 매니저"""
    token = _set_current_tenant(context)
    try:
        yield context
    finally:
        _reset_current_tenant(token)
