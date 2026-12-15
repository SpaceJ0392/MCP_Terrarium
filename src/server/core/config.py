"""
[설정] 환경 변수 및 백엔드 연동 URL 관리
"""

import os
from functools import lru_cache
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from server.core.constants import GEN_TOOL_PATH, SANDBOX_PATH, TOOL_REGISTRY_DB_PATH
from server.core.domain import BASE_ALLOWED_PERMISSIONS
from server.services.utility.file import get_project_root

ROOT = get_project_root()


def _get_package_version() -> str:
    try:
        return version("server")
    except PackageNotFoundError:
        return "0.0.0-dev"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", extra="ignore"
    )

    # 현재 실행 환경 구분용 필드 추가
    app_env: Literal["dev", "prod", "test"] = "dev"
    server_name: str = "mcp-terrarium"
    server_version: str = _get_package_version()
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"

    # 전송 계층
    mcp_transport: Literal["stdio", "http"] = "stdio"
    mcp_host: str = "127.0.0.1"
    mcp_port: int = 8001
    mcp_public_url: str = "http://127.0.0.1:8001/mcp"

    # 선택적 외부 OIDC / JWT 연동 (미설정 시 비활성화) [OAuth 2.1 인가 서버 설정 (http 모드에서 사용)]
    oauth_issuer: str | None = None
    oauth_jwks_url: str | None = None
    oauth_audience: str | None = None

    # M2M/내부 워커용 정적 API Key 매핑
    # 형식: {"sk-worker-1": "t_1001[테넌트명]:svc_worker:ledger:read,tax:submit"}
    static_api_keys: dict[str, str] = Field(default_factory=dict[str, str])

    # 메인 백엔드 (NestJS / Spring) 연동 설정
    backend_base_url: str = "http://127.0.0.1:8080"
    backend_timeout_sec: float = 10.0
    backend_api_key: SecretStr | None = None

    # 영속 저장소 및 샌드박스 경로
    tool_db_path: Path = ROOT / TOOL_REGISTRY_DB_PATH
    sandbox_path: Path = ROOT / SANDBOX_PATH
    gen_tool_path: Path = ROOT / GEN_TOOL_PATH

    # 독립 클라이언트 인증 및 IP 격리 정책
    client_api_keys: dict[str, str] = (
        {}
    )  # API Key -> client_id 매핑 (예: {"sk-live-web": "main_web"})
    client_api_permissions: dict[str, list[str]] = Field(
        default_factory=dict
    )  # client_id -> 해당 키에 허용된 최대 권한 목록 (예: {"main_web": ["general:read", "terrarium:read", "terrarium:write"]})

    # 익명 클라이언트 설정
    allow_anonymous_clients: bool = (
        False  # 외부 일반 클라이언트(Claude Code 등)의 키 없는 접속 허용 여부
    )
    trust_proxy_headers: bool = False
    anonymous_permissions: tuple[str, ...] = tuple(
        BASE_ALLOWED_PERMISSIONS
    )  # 외부 비인증 클라이언트에 부여할 기본 공용 권한

    @property
    def resolved_jwks_url(self) -> str | None:
        if self.oauth_jwks_url:
            return self.oauth_jwks_url
        if self.oauth_issuer:
            return f"{self.oauth_issuer.rstrip('/')}/.well-known/jwks.json"
        return None

    @property
    def resolved_audience(self) -> str:
        return self.oauth_audience or self.mcp_public_url


@lru_cache
def get_settings() -> Settings:
    env = os.getenv("APP_ENV", "dev").lower()

    class RuntimeSettings(Settings):
        model_config = SettingsConfigDict(
            env_file=(".env", f".env.{env}"),
            env_file_encoding="utf-8",
            extra="ignore",
        )

    return RuntimeSettings()
