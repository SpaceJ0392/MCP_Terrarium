"""
[서버 전반] - 커넥션 풀 및 인증 컨텍스트 주입
"""

from collections.abc import AsyncIterator
from typing import Annotated

import httpx
from fastmcp import FastMCP
from fastmcp.dependencies import Depends
from fastmcp.server.dependencies import get_context
from fastmcp.server.lifespan import lifespan

from server.core.config import get_settings
from server.core.context import TenantContext, get_tenant_context
from server.core.decorator import PrimitiveSpec
from server.repositories.tool_repository import tool_repository


def build_app_lifespan(spec_map: dict[str, PrimitiveSpec]):
    @lifespan
    async def app_lifespan(server: FastMCP) -> AsyncIterator[dict[str, object]]:
        """서버 기동 시 공용 HTTP 커넥션 풀을 생성, 종료 시 정리"""
        config = get_settings()

        # SQL FTS5 도구 레지스티르 초기화 및 기존 도구 동기화
        await tool_repository.init_schema()
        await tool_repository.sync_from_specs(spec_map)

        # @fixme - 백엔드 외 외부 클라이언트 접근 가능하므로, 동적 클라이언트로 수정 필요
        http_client = httpx.AsyncClient(
            base_url=config.backend_base_url, timeout=config.backend_timeout_sec
        )

        try:
            yield {"http": http_client}
        finally:
            await http_client.aclose()
            await tool_repository.dispose()

    return app_lifespan


def get_http_client() -> httpx.AsyncClient:
    """lifespan에서 생성된 공용 httpx.AsyncClient를 함수 인자로 주입"""
    context = get_context()
    return context.lifespan_context["http"]


HttpClientDep = Annotated[httpx.AsyncClient, Depends(get_http_client)]
TenantDep = Annotated[TenantContext, Depends(get_tenant_context)]
