"""
[전역 상수] 전역에서 사용하는 상수 - 관리 일원화
"""

from typing import Final

# 메타데이터 key 명
TOOL_META_ATTR = "__mcp_tool_meta"
RESOURCE_META_ATTR = "__mcp_resource_meta"
PROMPT_META_ATTR = "__mcp_prompt_meta"

# 테넌트용 상수
HEADER_TENANT_ID: Final[str] = "X-Tenant-ID"
HEADER_AUTHORIZATION: Final[str] = "Authorization"

# 개발용 테넌트 ID
DEV_DEFAULT_TENANT_ID: Final[str] = "dev_tenant"
DEV_DEFAULT_USER_ID: Final[str] = "dev_user"
