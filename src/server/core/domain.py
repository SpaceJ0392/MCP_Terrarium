"""
[도메인] 권한 등 도메인 제약 사항 중앙 통제
"""

import re
from enum import StrEnum
from typing import Final

"""권한 문자열 패턴 강제"""

_ALLOWED_PERMISSION_ACTIONS: Final[tuple[str, ...]] = (  # Action Type
    "read",
    "write",
    "delete",
    "execute",
)

_ACTION_EXPRESSION: Final[str] = "|".join(_ALLOWED_PERMISSION_ACTIONS)

PERMISSION_PATTERN = re.compile(
    rf"^[a-z][a-z0-9_]*:({_ACTION_EXPRESSION})$"
)  # 패턴 탐색
PERMISSION_GUIDE: Final[str] = f"<domain>:<{_ACTION_EXPRESSION}>"  # 에러 가이드


class PermissionDomain(StrEnum):
    """시스템 전체에서 인정되는 권한 도메인"""

    TERRARIUM = "terrarium"
