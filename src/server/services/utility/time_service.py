"""
[도메인 서비스] FashMCP 비의존 순수 로직
"""

from datetime import datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from server.core.decorator import service
from server.core.exceptions import DomainPolicyError


@service
class TimeService:
    """비즈니스 로직 담당 (MCP 프로토콜 비의존)"""

    def get_current_time(self, timezone: str | None = None) -> str:
        if timezone is None:
            now = datetime.now().astimezone()
        else:
            try:
                now = datetime.now(ZoneInfo(timezone))
            except ZoneInfoNotFoundError as exc:
                raise DomainPolicyError(
                    f"'{timezone}'은(는) 유호하지 않은 타임존입니다.  "
                    "IANA 표준 형식을 사용하세요."
                ) from exc
        return now.strftime("%Y.%m.%d %H:%M:%S.%f")[:-3] + f" {now.tzname()}"
