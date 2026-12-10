"""
[서버 전반] - 커넥션 풀 및 인증 컨텍스트 주입
"""

from collections.abc import AsyncIterator
from typing import Annotated, Any, cast

import httpx
from fastmcp import FastMCP
from fastmcp.dependencies import Depends
from fastmcp.server.dependencies import get_access_token, get_context
from fastmcp.server.lifespan import lifespan

from server.core.config import get_settings
from server.core.context import TenantContext


@lifespan
async def app_lifespan(server: FastMCP) -> AsyncIterator[dict[str, object]]:
    """서버 기동 시 공용 HTTP 커넥션 풀을 생성, 종료 시 정리"""
    config = get_settings()

    # @fixme - 백엔드 외 외부 클라이언트 접근 가능하므로, 동적 클라이언트로 수정 필요
    http_client = httpx.AsyncClient(
        base_url=config.backend_base_url, timeout=config.backend_timeout_sec
    )

    try:
        yield {"http": http_client}
    finally:
        await http_client.aclose()


def get_http_client() -> httpx.AsyncClient:
    """lifespan에서 생성된 공용 httpx.AsyncClient를 함수 인자로 주입"""
    context = get_context()
    return context.lifespan_context["http"]


def get_tenant_context() -> TenantContext:
    """FastMCP 내장 인증이 검증한 AccessToken에서 테넌트 및 권한 컨텍스트 추출"""
    token = get_access_token()
    if token is None:
        """stdio 용 풀백"""
        if get_settings().mcp_transport == "stdio":
            return TenantContext.dev_default()
        raise PermissionError("인증용 엑세스 토큰이 없습니다.")

    claims: dict[str, Any] = token.claims or {}

    # 사용자 식별자 필수
    if not isinstance((user_id := claims.get("sub")), str) or not user_id.strip():
        raise PermissionError(
            "토큰에 유효한 'sub' 클레임이 없어 요청이 차단되었습니다."
        )

    # 테넌트 식별자 없으면 None
    tenant_id = _extract_non_empty_str(claims.get("tenant_id"))
    # 활성 툴셋 파싱 (미지정시 None -> 전체 툴셋 허용)
    active_toolsets = _extract_str_frozenset(claims.get("toolsets"))

    return TenantContext(
        tenant_id=tenant_id,
        user_id=str(claims["sub"]),
        permissions=frozenset(token.scopes),
        access_token=token.token,
        active_toolsets=active_toolsets,
    )


def _extract_non_empty_str(value: Any) -> str | None:
    """타입 체킹 helper"""
    if isinstance(value, str):
        return value.strip() or None
    if isinstance(value, int) and not isinstance(value, bool):
        return str(value)
    return None


def _extract_str_frozenset(value: Any) -> frozenset[str] | None:
    if not isinstance(value, list):
        return None
    items: list[Any] = cast(list[Any], value)
    return frozenset(t.strip() for t in items if isinstance(t, str) and t.strip())


HttpClientDep = Annotated[httpx.AsyncClient, Depends(get_http_client)]
TenantDep = Annotated[TenantContext, Depends(get_tenant_context)]
