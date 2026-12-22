"""
[미들웨어] - MCP 미들웨어 : MCP 프로토콜 내부 보안 (토큰 검증 및 AccessContext 바인딩, list_* 시야 필터링, 실행 권한 검증)
"""

import logging
import time
from collections.abc import Sequence
from typing import Any, Final, Protocol

from fastmcp.exceptions import McpError, ToolError
from fastmcp.prompts.base import Prompt
from fastmcp.resources.base import Resource
from fastmcp.server.dependencies import AccessToken, get_http_headers
from fastmcp.server.middleware import CallNext, Middleware, MiddlewareContext
from fastmcp.tools import Tool
from mcp import ListPromptsRequest, ListResourcesRequest
from mcp_types import INVALID_REQUEST, ListToolsRequest
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from server.core.config import get_settings
from server.core.constants import DEV_STDIO_ENVS, HEADER_API_KEY
from server.core.context import (
    AccessContext,
    bind_access_context,
    resolve_http_access_context,
)
from server.core.decorator import PrimitiveSpec
from server.core.exceptions import DomainPolicyError
from server.core.lifespans import get_access_context

logger = logging.getLogger("mcp_terrarium.log")

# mcp SDK의 initialize 버전 프로브가 인증 에러를 프로토콜 버전 에러로 덮어쓰지 않도록
# 세션 생명주기 메시지 3종만 통과시키고, 나머지 모든 RPC 메서드는 전수 차단(Fail-Closed)
_HANDSHAKE_METHODS: Final[frozenset[str]] = frozenset(
    {"initialize", "notifications/initialized", "ping", "server/discover"}
)
# HTTP 입구 게이트를 인증 없이 통과시키는 공개 경로 (RFC 9728 메타데이터 + 헬스체크)
_PUBLIC_HTTP_PATHS: Final[frozenset[str]] = frozenset(
    {
        "/.well-known/oauth-protected-resource",
        "/.well-known/oauth-protected-resource/mcp",
        "/health",
    }
)

# 로그를 기록한 API 호출 경로
_AUDITED_METHODS: Final[frozenset[str]] = frozenset(
    {"tools/call", "resources/read", "prompts/get"}
)


def _extract_target(message: Any) -> str:
    """MCP 요청 객체에서 도구명(name) 또는 리소스 URI 추출"""
    if (name := getattr(message, "name", None)) is not None:
        return str(name)
    if (uri := getattr(message, "uri", None)) is not None:
        return str(uri)
    return "-"


class VerifierProtocol(Protocol):
    """JWTVerifier 및 테스트용 MockJWTVerifier가 공통으로 충족하는 검증기 계약"""

    async def verify_token(self, token: str) -> AccessToken | None: ...


class AccessControlMiddleware(Middleware):
    """요청 입구 인증 정규화 + 프리미티브 시야(tools/resources/prompts) 필터링 통합 미들웨어"""

    def __init__(
        self,
        spec_map: dict[str, PrimitiveSpec],
        verifier: VerifierProtocol | None = None,
    ) -> None:
        self._spec_map = spec_map
        self._verifier = verifier

    async def on_message(
        self, context: MiddlewareContext[Any], call_next: CallNext[Any, Any]
    ) -> Any:
        if context.method in _HANDSHAKE_METHODS:
            return await call_next(context)

        settings = get_settings()
        started = time.perf_counter()
        target = _extract_target(context.message)
        should_audit = context.method in _AUDITED_METHODS

        # initialize를 포함한 모든 MCP 메시지를 예외 없이 인증·정규화 - 인증 정규화 (stdio + dev/test vs HTTP)
        try:
            if settings.mcp_transport == "stdio":
                if settings.app_env not in DEV_STDIO_ENVS:
                    raise PermissionError("stdio 전송은 dev/test 환경만 가능합니다.")
                with bind_access_context(AccessContext.dev_default()):
                    return await call_next(context)

            # Authorization 헤더에서 Bearer 토큰을 직접 검증
            raw_headers = get_http_headers() or {}
            headers = {k.lower(): v for k, v in raw_headers.items()}
            verified_token = await self._verify_bearer_header(
                headers.get("authorization", ""), self._verifier
            )

            # JWT(기존/신규 검증), X-API-Key, 익명 경로 모두 이곳으로 합류
            access_ctx = resolve_http_access_context(
                settings, verified_token=verified_token
            )
        except PermissionError as exc:
            elapsed_ms = (time.perf_counter() - started) * 1000
            logger.warning(
                "method=%s target=%s status=permission_rejected duration_ms=%.2f error=%s",
                context.method,
                target,
                elapsed_ms,
                exc,
            )
            # FastMCP/mcp SDK의 "Internal server error" 마스킹을 우회해 의도된 거부 사유를 전달
            raise McpError(code=INVALID_REQUEST, message=str(exc)) from exc

        # 바인딩 + 단일 감사 로그 (tools/call, resources/call, prompts/get 공통)
        with bind_access_context(access_ctx):
            try:
                if should_audit:
                    elapsed_ms = (time.perf_counter() - started) * 1000
                    logger.info(
                        "method=%s target=%s client=%s tenant=%s user=%s status=ok duration_ms=%.2f",
                        context.method,
                        target,
                        access_ctx.client_id,
                        access_ctx.tenant_id,
                        access_ctx.user_id,
                        elapsed_ms,
                    )
                return await call_next(context)
            except (
                McpError,
                ToolError,
                PermissionError,
                ValueError,
                DomainPolicyError,
            ) as exc:
                if should_audit:
                    elapsed_ms = (time.perf_counter() - started) * 1000
                    logger.warning(
                        "method=%s target=%s client=%s user=%s status=rejected duration_ms=%.2f error=%s",
                        context.method,
                        target,
                        access_ctx.client_id,
                        access_ctx.user_id,
                        elapsed_ms,
                        exc,
                    )
                raise
            except Exception:
                elapsed_ms = (time.perf_counter() - started) * 1000
                logger.exception(
                    "method=%s target=%s client=%s user=%s status=unhandled_error duration_ms=%.2f",
                    context.method,
                    target,
                    access_ctx.client_id,
                    access_ctx.user_id,
                    elapsed_ms,
                )
                raise

    async def _verify_bearer_header(
        self, auth_header: str, verifier: VerifierProtocol | None
    ) -> AccessToken | None:
        if not auth_header:
            return None

        scheme, _, raw_token = auth_header.partition(" ")
        token_str = raw_token.strip()

        if scheme.lower() != "bearer" or not token_str or verifier is None:
            raise PermissionError("유효하지 않은 Authorization 헤더입니다.")

        if (verified := await verifier.verify_token(token_str)) is None:
            raise PermissionError("유효하지 않거나, 만료된 액세스 토큰입니다.")

        return verified

    async def on_list_tools(
        self,
        context: MiddlewareContext[ListToolsRequest],
        call_next: CallNext[ListToolsRequest, Sequence[Tool]],
    ) -> Sequence[Tool]:
        tools = await call_next(context)
        access_ctx = get_access_context()
        return [
            tool
            for tool in tools
            if (spec := self._spec_map.get(f"tool:{tool.name}")) is None
            or access_ctx.can_access(spec)
        ]

    async def on_list_resources(
        self,
        context: MiddlewareContext[ListResourcesRequest],
        call_next: CallNext[ListResourcesRequest, Sequence[Resource]],
    ) -> Sequence[Resource]:
        resources = await call_next(context)
        access_ctx = get_access_context()
        return [
            res
            for res in resources
            if (spec := self._spec_map.get(f"resource:{res.uri}")) is None
            or access_ctx.can_access(spec)
        ]

    async def on_list_prompts(
        self,
        context: MiddlewareContext[ListPromptsRequest],
        call_next: CallNext[ListPromptsRequest, Sequence[Prompt]],
    ) -> Sequence[Prompt]:
        prompts = await call_next(context)
        access_ctx = get_access_context()
        return [
            prompt
            for prompt in prompts
            if (spec := self._spec_map.get(f"prompt:{prompt.name}")) is None
            or access_ctx.can_access(spec)
        ]


class HttpAuthFirstTouchMiddleware:
    """자격 증명 없는 첫 HTTP 접속 시 401 + WWW-Authenticate로 OAuth 2.1 로그인을 유도하는 경량 ASGI 미들웨어"""

    def __init__(self, app: ASGIApp) -> None:
        self._app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope.get("path", "") in _PUBLIC_HTTP_PATHS:
            await self._app(scope, receive, send)
            return

        settings = get_settings()
        # 익명 접속 불가 설정 시, api-key도 토큰도 없는 경우 방지
        if not settings.allow_anonymous_clients:
            api_key_header = HEADER_API_KEY.lower().encode("latin-1")
            has_credentials = any(
                k.lower() in (b"authorization", api_key_header) and v.strip()
                for k, v in scope.get("headers", [])
            )

            if not has_credentials:
                origin = settings.mcp_public_url.removesuffix("/mcp").rstrip("/")
                metadata_url = f"{origin}/.well-known/oauth-protected-resource"
                response = JSONResponse(
                    status_code=401,
                    content={
                        "error": "unauthorized",
                        "error_msg": "Authentication required",
                    },
                    headers={
                        "WWW-Authenticate": (
                            f'Bearer realm="mcp-terrarium" '
                            f'resource_metadata="{metadata_url}"'
                        )
                    },
                )
                await response(scope, receive, send)
                return

        await self._app(scope, receive, send)
