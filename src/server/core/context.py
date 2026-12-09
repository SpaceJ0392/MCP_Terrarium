"""
[미드웨어] - 테넌트 관리용 루프
"""

from collections.abc import Sequence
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
