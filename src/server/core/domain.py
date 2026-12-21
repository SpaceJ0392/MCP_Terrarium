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

"""기본적으로 허용 및 외부 OAuth 2.1 광고 대상 (도메인별 허용 액션 단일)"""
BASE_DOMAIN_ACTIONS: Final[dict[str, tuple[str, ...]]] = {
    "general": ("read",),
    "terrarium": ("read", "write", "execute"),
    "generated": ("read", "execute"),
}
