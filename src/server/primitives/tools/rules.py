from server.core.decorator import tool
from server.services.utility.file import read_project_text


@tool(permissions=("terrarium:read",), toolset="terrarium")
async def get_tool_generating_guidelines() -> str:
    """
    새로운 MCP 도구를 생성하기 전에 반드시 호출해야 하는 아키텍처 헌법(AGENTS.md)과
    계층 경계, 보안 금지 목록, 표준 코드 템플릿을 반환합니다.
    """
    return read_project_text("AGENTS.md")
