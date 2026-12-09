from server.core.decorator import resource
from server.services.utility.file import read_project_text


@resource(
    "terrarium://rules/agents",
    name="agents_architecture_rules",
    description=(
        "mcp-terrarium MCP 서버의 아키텍쳐 규칙, 계층 경계, 보안 금지사항 및 "
        "표준 도구 코드 템플릿(AGENTS.md)을 반환합니다. "
        "새 도구를 생성하거나, 수정하기 전 반드시 먼저 읽어야 합니다."
    ),
    mime_type="text/markdown",
)
async def read_agents_rules() -> str:
    """프로젝트 루트의 AGENTS.md 전문을 읽어 마크다운 텍스트를 반환합니다."""
    return read_project_text("AGENTS.md")
