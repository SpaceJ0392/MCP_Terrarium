"""
[전역 상수] 전역에서 사용하는 상수 - 관리 일원화
"""

from pathlib import Path
from typing import Final

# 기본 식별자 상수
DEV_DEFAULT_CLIENT_ID: Final[str] = "dev"
DEV_DEFAULT_USER_ID: Final[str] = "dev_user"
DEV_DEFAULT_TENANT_ID: Final[str] = "dev_tenant"

# 툴셋 필터링이 켜져도 항상 노출되는 코어 툴셋
CORE_TOOLSETS: Final[frozenset[str]] = frozenset({"default", "terrarium"})

# generated/ 하위 디렉터리 매핑 예약어 (Windows 경로 호환을 위해 ':' 대신 디렉터리 계층 사용)
# - generated/_global/<tool>.py                 -> owner_scope = None (전 클라이언트 공용)
# - generated/<client_id>/_shared/<tool>.py     -> owner_scope = "<client_id>"
# - generated/<client_id>/<tenant_id>/<tool>.py -> owner_scope = "<client_id>:<tenant_id>"
GENERATED_PKG_SEGMENT: Final[str] = "generated"
SCOPE_GLOBAL_DIR: Final[str] = "_global"
SCOPE_CLIENT_SHARED_DIR: Final[str] = "_shared"

# HTTP 입구 헤더 이름 (소문자 정규화 기준)
HEADER_API_KEY: Final[str] = "x-api-key"
HEADER_CLIENT_ID: Final[str] = "x-client-id"
HEADER_TENANT_ID: Final[str] = "x-tenant-id"
HEADER_USER_ID: Final[str] = "x-user-id"
HEADER_TOOLSETS: Final[str] = "x-toolsets"
HEADER_PERMISSIONS: Final[str] = "x-permissions"
HEADER_AUTHORIZATION: Final[str] = "Authorization"

# path
TOOL_REGISTRY_DB_PATH: Final[Path] = Path("data/tool_registry.db")  # Sqlite3
SANDBOX_PATH: Final[Path] = Path("sandoox")  # Sandbox
GEN_TOOL_PATH: Final[Path] = Path(
    "src/server/primitives/tools/generated"
)  # generated tool

# Extra metadata
SPEC_ATTR = "__mcp_primitive_spec"  # 메타데이터 key 명
ROOT_TARGET_FILE: Final[str] = "pyproject.toml"  # 루트 디렉터리 탐색을 위한 Target 파일
