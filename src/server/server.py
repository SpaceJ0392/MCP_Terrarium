"""
[조립 루트] FastMCP 생성, LifeSpan, DI
"""

import logging
from contextlib import asynccontextmanager

import httpx
from fastmcp import FastMCP

from server import prompts, resources, services, tools
from server.core.config import Settings, get_settings
from server.core.constants import HEADER_AUTHORIZATION, HEADER_TENANT_ID
from server.core.container import InjectionContainer, scan_packages
from server.core.context import get_current_tenant_or_none

logger = logging.getLogger("mcp_terrarium.server")


async def _inject_tenant_headers(request: httpx.Request) -> None:
    """API 호출 직전 현재 요청의 테넌트/인증 헤더를 자동 주입"""
    if (context := get_current_tenant_or_none()) is None:
        return

    request.headers[HEADER_TENANT_ID] = context.tenant_id
    if context.access_token:
        request.headers[HEADER_AUTHORIZATION] = f"Bearer {context.access_token}"


def build_mcp_server(settings: Settings | None = None) -> FastMCP:
    config = settings or get_settings()
    container = InjectionContainer()

    # 인프라 객체만 명시적으로 등록 (비즈니스 서비스는 @service로 자동 스캔)
    http_backend_client = httpx.AsyncClient(
        base_url=config.backend_base_url,
        timeout=config.backend_timeout_sec,
        event_hooks={
            "request": [_inject_tenant_headers]
        },  # request 시, 테넌트 자동 주입
    )

    container.register_instance(Settings, config)
    container.register_instance(httpx.AsyncClient, http_backend_client)

    @asynccontextmanager
    async def lifespan(server: FastMCP):
        logger.info("MCP Server initialized (backend=%s)", config.backend_base_url)
        try:
            yield
        finally:
            await http_backend_client.aclose()
            logger.info("MCP Server closed")

    mcp = FastMCP(
        name=config.server_name, version=config.server_version, lifespan=lifespan
    )

    # services와 Primitives 패키지를 자동 스캔해 의존성 그래프 전체 조립 및 바인딩
    scan_packages(services, tools, prompts, resources)
    container.bind_primitives(mcp)

    return mcp
