"""
[전역 상수] 전역에서 사용하는 상수 - 관리 일원화
"""

import re
from pathlib import Path
from typing import Final

from server.core.domain import (
    BASE_DOMAIN_ACTIONS,
    PERMISSION_ACTIONS,
    PERMISSION_DOMAINS,
    TOOLSET_DOMAINS,
)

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
GEN_TYPE_PATH: Final[Path] = Path("src/server/core")
TOOL_REGISTRY_DB_PATH: Final[Path] = Path("data/tool_registry.db")  # Sqlite3
SANDBOX_PATH: Final[Path] = Path("sandbox")  # Sandbox
GEN_TOOL_PATH: Final[Path] = Path(
    "src/server/primitives/tools/generated"
)  # generated tool

# 인가 path (HTTP 입구 게이트 + RFC 9728 메타데이터 전담)
PUBLIC_DISCOVERY_PATHS: Final[frozenset[str]] = frozenset(
    {"/.well-known/oauth-protected-resource", "/health"}
)

"""런타임 검증용 상수 (Literal 정의에서 자동 파생 — 중복 하드코딩 없음)"""
ALLOWED_ACTIONS: Final[frozenset[str]] = frozenset(PERMISSION_ACTIONS)
ALLOWED_DOMAINS: Final[frozenset[str]] = frozenset(PERMISSION_DOMAINS)
ALLOWED_TOOLSETS: Final[frozenset[str]] = frozenset(TOOLSET_DOMAINS)
ALLOWED_PERMISSIONS: Final[frozenset[str]] = frozenset(
    f"{d}:{a}" for d in PERMISSION_DOMAINS for a in PERMISSION_ACTIONS
)

# 기본적으로 모두에게 제공되는 권한
BASE_ALLOWED_PERMISSIONS: Final[frozenset[str]] = frozenset(
    f"{d}:{a}" for d, actions in BASE_DOMAIN_ACTIONS.items() for a in actions
)

# 외부 OAuth 2.1 클라이언트에 RFC 9728 메타데이터로 광고할 스코프
OAUTH_ADVERISED_SCOPES: Final[tuple[str, ...]] = tuple(
    f"{d}:{a}" for d, actions in BASE_DOMAIN_ACTIONS.items() for a in actions
)

# 오타·불일치 방지 (모듈 로드 시점에 전체 집합의 부분집합인지 즉시 검증)
assert set(BASE_ALLOWED_PERMISSIONS).issubset(ALLOWED_PERMISSIONS)

# 권한 패턴 불일치 방지
PERMISSION_PATTERN: Final[re.Pattern[str]] = re.compile(
    rf"^({'|'.join(PERMISSION_DOMAINS)}):({'|'.join(PERMISSION_ACTIONS)})$"
)

# Extra metadata
SPEC_ATTR = "__mcp_primitive_spec"  # 메타데이터 key 명
ROOT_TARGET_FILE: Final[str] = "pyproject.toml"  # 루트 디렉터리 탐색을 위한 Target 파일
DEV_STDIO_ENVS: Final[frozenset[str]] = frozenset({"dev", "test"})
