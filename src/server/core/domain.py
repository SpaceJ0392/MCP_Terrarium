"""
[도메인] 권한 등 도메인 제약 사항 중앙 통제
"""

from typing import Final

"""시스템 전체에서 인정되는 권한 도메인"""
PERMISSION_ACTIONS: Final[tuple[str, ...]] = (
    "read",
    "write",
    "delete",
    "execute",
)  # Action Type

PERMISSION_DOMAINS: Final[tuple[str, ...]] = ("terrarium", "generated", "general")
TOOLSET_DOMAINS: Final[tuple[str, ...]] = ("default", "generated", "terrarium")


"""런타임 검증용 상수 (Literal 정의에서 자동 파생 — 중복 하드코딩 없음)"""
ALLOWED_ACTIONS: Final[frozenset[str]] = frozenset(PERMISSION_ACTIONS)
ALLOWED_DOMAINS: Final[frozenset[str]] = frozenset(PERMISSION_DOMAINS)
ALLOWED_TOOLSETS: Final[frozenset[str]] = frozenset(TOOLSET_DOMAINS)
ALLOWED_PERMISSIONS: Final[frozenset[str]] = frozenset(
    f"{d}:{a}" for d in PERMISSION_DOMAINS for a in PERMISSION_ACTIONS
)
