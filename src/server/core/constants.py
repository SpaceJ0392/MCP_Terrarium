"""
[전역 상수] 전역에서 사용하는 상수 - 관리 일원화
"""

from typing import Final

# 메타데이터 key 명
SPEC_ATTR = "__mcp_primitive_spec"

# 테넌트용 상수
HEADER_TENANT_ID: Final[str] = "X-Tenant-ID"
HEADER_AUTHORIZATION: Final[str] = "Authorization"

# 개발용 테넌트 ID
DEV_DEFAULT_TENANT_ID: Final[str] = "dev_tenant"
DEV_DEFAULT_USER_ID: Final[str] = "dev_user"

# 루트 디렉터리 탐색을 위한 지정 폴더
ROOT_TARGET_FILE: Final[str] = "pyproject.toml"
