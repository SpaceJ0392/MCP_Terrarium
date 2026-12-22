"""
[조립 루트] FastMCP 생성, LifeSpan, 프리미티브 바인딩, 미들웨어·게이트 결합
"""

import logging

from fastmcp import FastMCP
from fastmcp.server.auth import JWTVerifier
from starlette.middleware import Middleware as HttpMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse

from server.core.config import Settings, get_settings
from server.core.constants import DEV_STDIO_ENVS, OAUTH_ADVERISED_SCOPES
from server.core.decorator import PrimitiveSpec, register_primitives
from server.core.lifespans import build_app_lifespan
from server.core.middware import AccessControlMiddleware, HttpAuthFirstTouchMiddleware
from server.primitives import prompts, resources, tools

logger = logging.getLogger("mcp_terrarium.server")


def _build_auth_provider(config: Settings) -> JWTVerifier | None:
    """http 전송 모드일 때, OIDC/JWKS 기반 JWT 검증기 생성"""
    if (
        config.mcp_transport != "http"
        or not config.resolved_jwks_url
        or not config.oauth_issuer
    ):
        return None

    return JWTVerifier(
        jwks_uri=config.resolved_jwks_url,
        issuer=config.oauth_issuer,
        audience=config.resolved_audience,
    )


def _register_custom_route(mcp: FastMCP, config: Settings) -> None:
    """RFC 9728 OAuth 2.1 보호 리소스 메타데이터 및 헬스체크 공개 라우트 등록"""

    resource_url = config.mcp_public_url.rstrip("/")
    auth_servers = [config.oauth_issuer] if config.oauth_issuer else []

    @mcp.custom_route("/.well-known/oauth-protected-resource", methods=["GET"])
    @mcp.custom_route("/.well-known/oauth-protected-resource/mcp", methods=["GET"])
    async def oauth_protected_resource(_request: Request) -> JSONResponse:
        return JSONResponse(
            {
                "resource": resource_url,
                "authorization_servers": auth_servers,
                "bearer_methods_supported": ["header"],
                "scopes_supported": list(OAUTH_ADVERISED_SCOPES),
            }
        )

    @mcp.custom_route("/health", methods=["GET"])
    async def health(_request: Request) -> JSONResponse:
        return JSONResponse({"status": "ok"})


def _build_http_middleware() -> list[HttpMiddleware]:
    """Streamable HTTP 전송 계층에 장착할 OAuth 2.1 401 디스커버리 미들웨어 목록"""
    return [HttpMiddleware(HttpAuthFirstTouchMiddleware)]


def build_mcp_server(settings: Settings | None = None) -> FastMCP:
    """FastMCP 코어 서버 조립 (stdio 및 인메모리 테스트 진입점)"""
    spec_map: dict[str, PrimitiveSpec] = {}
    config = settings or get_settings()

    mcp = FastMCP(
        name=config.server_name,
        version=config.server_version,
        instructions="",  # @fixme - 차후, string 채울 것
        auth=None,
        lifespan=build_app_lifespan(spec_map),
        mask_error_details=True,
    )

    # 수집된 권한 맵 기반으로 list_tools / list_resources / list_prompts 시야 필터링
    spec_map.update(register_primitives(mcp, [tools, resources, prompts]))
    mcp.add_middleware(
        AccessControlMiddleware(spec_map, verifier=_build_auth_provider(config))
    )

    if config.mcp_transport == "http":
        _register_custom_route(mcp, config)

    return mcp


def run_mcp_server(settings: Settings | None = None) -> None:
    settings = settings or get_settings()
    mcp = build_mcp_server()

    if settings.mcp_transport == "http":
        logger.info(
            "Starting %s via Streamable HTTP (http://%s:%d/mcp) | env: %s",
            settings.server_name,
            settings.mcp_host,
            settings.mcp_port,
            settings.app_env,
        )
        mcp.run(
            transport=settings.mcp_transport,
            host=settings.mcp_host,
            port=settings.mcp_port,
            middleware=_build_http_middleware(),
        )
    else:
        if settings.app_env not in DEV_STDIO_ENVS:
            raise RuntimeError(
                f"stdio 전송은 dev/test 환경에서만 허용하니다 (APP_ENV={settings.app_env})"
            )

        logger.info(
            "Starting %s via stdio | env: %s",
            settings.server_name,
            settings.app_env,
        )
        mcp.run(transport=settings.mcp_transport)
