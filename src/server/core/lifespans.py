"""
[서버 전반] - 커넥션 풀 및 인증 컨텍스트 주입
"""

from collections.abc import AsyncIterator
from typing import Annotated, cast

import httpx
from fastmcp import FastMCP
from fastmcp.dependencies import Depends
from fastmcp.server.dependencies import get_context
from fastmcp.server.lifespan import lifespan

from server.core.config import Settings, get_settings
from server.core.container import AppContainer
from server.core.context import AccessContext, get_access_context
from server.core.decorator import PrimitiveSpec
from server.repositories.tool_repository import ToolRepository


def build_app_lifespan(spec_map: dict[str, PrimitiveSpec]):
    @lifespan
    async def app_lifespan(server: FastMCP) -> AsyncIterator[dict[str, object]]:
        """서버 기동 시 공용 HTTP 커넥션 풀을 생성, 종료 시 정리"""
        config = get_settings()

        # 특정 백엔드 URL에 종속되지 않는 순수 범용 외부 HTTP 클라이언트
        external_http = httpx.AsyncClient(timeout=config.backend_timeout_sec)

        container = AppContainer()
        container.register_instance(Settings, config)
        container.register_instance(FastMCP, server)
        container.register_instance(httpx.AsyncClient, external_http)

        try:
            await container.start()
            # 서버 기동 시점 1회 부트스트랩: spec_map을 DB 카탈로그와 동기화
            await container.resolve(ToolRepository).sync_from_specs(spec_map)
            yield {"http": external_http, "spec_map": spec_map, "container": container}
        finally:
            await external_http.aclose()
            await container.close()

    return app_lifespan


def get_http_client() -> httpx.AsyncClient:
    """외부 API 및 동적 URL 호출, 범용 도구용 HTTP 클라이언트"""
    context = get_context()
    return context.lifespan_context["http"]


def get_spec_map() -> dict[str, PrimitiveSpec]:
    """런타임 등록된 프리미티브 스펙 맵 반환 (동적 실행 및 핫 리로드용)"""
    context = get_context()
    return cast(dict[str, PrimitiveSpec], context.lifespan_context["spec_map"])


# 도구 함수 시그니처에서 사용할 Annotated 의존성 별칭 (Ruff B008 회피)
type HttpDep = Annotated[httpx.AsyncClient, Depends(get_http_client)]
type AccessDep = Annotated[AccessContext, Depends(get_access_context)]
type SpecMapDep = Annotated[dict[str, PrimitiveSpec], Depends(get_spec_map)]
