"""
[MCP 인터페이스] 유틸리티 도메인 @mcp.tool()
"""

from server.core.decorator import mcp_tool, mcp_tools
from server.services.utility.utility_bundle import UtilityServices


@mcp_tools
class UtilityTools:
    """유틸리티 도메일 통합 컨트롤러"""

    def __init__(self, services: UtilityServices) -> None:
        self._services = services

    @mcp_tool
    async def get_now(self, timezone: str | None = None) -> str:
        """
        요청한 타임존의 현재 날짜와 시각을 반환합니다. (형식: YYYY.MM.DD HH:MM:SS.fff)

        Args:
            timezone: 반드시 IANA 타임존 표준 식별자만 입력하세요.
                      (올바른 예: 'Asia/Seoul', 'America/New_York', 'UTC' /
                       사용 금지: 'Korea Standard Time', 'EST', 'KST')
                      생략 시 서버 기본 시간대 기준으로 반환합니다.
        """
        return self._services.time.get_current_time(timezone=timezone)
