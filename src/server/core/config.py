"""
[설정] 환경 변수 및 백엔드 연동 URL 관리
"""

from functools import lru_cache
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from server.core.constants import GEN_TOOL_PATH, SANDBOX_PATH, TOOL_REGISTRY_DB_PATH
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

    server_name: str = "mcp-terrarium"
    server_version: str = _get_package_version()
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"

    # 전송 계층
    mcp_transport: Literal["stdio", "http"] = "stdio"
    mcp_host: str = "127.0.0.1"
    mcp_port: int = 8001
    mcp_public_url: str = "http://127.0.0.1:8001/mcp"

    # OAuth 2.1 인가 서버 설정 (http 모드에서 사용)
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

    # sandbox / tool registry / tool path 연동
    tool_db_path: Path = ROOT / TOOL_REGISTRY_DB_PATH
    sandbox_path: Path = ROOT / SANDBOX_PATH
    gen_tool_path: Path = ROOT / GEN_TOOL_PATH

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
    return Settings()
