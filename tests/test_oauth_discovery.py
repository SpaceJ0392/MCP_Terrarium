from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
import pytest
from pytest import MonkeyPatch

from server.core.config import Settings
from server.server import build_http_middleware, build_mcp_server


@asynccontextmanager
async def _create_http_client(
    monkeypatch: MonkeyPatch,
    tmp_path: Path,
    settings: Settings,
) -> AsyncGenerator[httpx.AsyncClient]:
    """HttpFirstTouchMiddleware와 결합한 인메모리 HTTP 클라이언트"""
    monkeypatch.setattr("server.core.config.get_settings", lambda: settings)
    monkeypatch.setattr("server.core.lifespans.get_settings", lambda: settings)
    monkeypatch.setattr("server.core.middware.get_settings", lambda: settings)
    monkeypatch.setattr("server.core.context.get_settings", lambda: settings)

    test_settings = Settings(tool_db_path=tmp_path / "test_registry.db")
    monkeypatch.setattr("server.core.lifespans.get_settings", lambda: test_settings)

    mcp = build_mcp_server(settings)
    app = mcp.http_app(middleware=build_http_middleware())

    # Streamable HTTP 세션 매니저 초기화 및 종료를 위해 lifespan 컨텍스트 함께 실행
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1:3000"
        ) as client,
    ):
        yield client


def _init_payload() -> dict[str, object]:
    return {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": "2025-03-26",
            "capabilites": {},
            "clientInfo": {"name": "pytest-client", "version": "1.0.0"},
        },
    }


async def test_well_known_discovery_and_health_bypass_401(
    monkeypatch: MonkeyPatch, tmp_path: Path
) -> None:
    """익명 비활성화 상태에서도 RFC 9728 메타데이터 2개 경로와 /health는 200 OK를 반환한다."""
    settings = Settings(
        mcp_transport="http",
        mcp_public_url="https://mcp.example.com/mcp",
        oauth_issuer="https://auth.example.com",
        allow_anonymous_clients=False,
    )

    async with _create_http_client(
        monkeypatch=monkeypatch, settings=settings, tmp_path=tmp_path
    ) as client:
        for discovery_path in (
            "/.well-known/oauth-protected-resource",
            "/.well-known/oauth-protected-resource/mcp",
        ):
            res = await client.get(discovery_path)
            assert res.status_code == 200

            body = res.json()
            assert body["resource"] == "https://mcp.example.com/mcp"
            assert body["authorization_servers"] == ["https://auth.example.com"]
            assert body["bearer_methods_supported"] == ["header"]
            assert isinstance(body["scopes_supported"], list)
            assert "general:read" in body["scopes_supported"]

        health_res = await client.get("/health")
        assert health_res.status_code == 200
        assert health_res.json() == {"status": "ok"}


async def test_unauth_mcp_request_returns_401_with_www_auth(
    monkeypatch: MonkeyPatch, tmp_path: Path
) -> None:
    """자격 증명 없는 /mcp 요청은 401과 RFC 9728 resource_metadata가 담긴 WWW-Authenticate를 반환한다."""
    settings = Settings(
        mcp_transport="http",
        mcp_public_url="https://mcp.example.com/mcp",
        oauth_issuer="https://auth.example.com",
        allow_anonymous_clients=False,
    )

    async with _create_http_client(
        monkeypatch=monkeypatch, settings=settings, tmp_path=tmp_path
    ) as client:
        res = await client.post(
            "/mcp",
            headers={"Accept": "application/json, text/event-stream"},
            json=_init_payload(),
        )

        assert res.status_code == 401
        assert res.json() == {
            "error": "unauthorized",
            "error_msg": "Authentication required",
        }

        www_auth = res.headers.get("www-authenticate", "")
        assert 'Bearer realm="mcp-terrarium"' in www_auth
        assert (
            'resource_metadata="https://mcp.example.com/.well-known/oauth-protected-resource"'
            in www_auth
        )


@pytest.mark.parametrize(
    "blank_headers",
    [
        {"Authorization": "     "},
        {"X-API-Key": "     "},
        {"Authorization": "", "X-API-Key": ""},
    ],
)
async def test_whitespace_only_credentials_still_trigger_401(
    monkeypatch: MonkeyPatch, blank_headers: dict[str, str], tmp_path: Path
) -> None:
    """공백만 채워진 빈 인증 헤더는 자격 증명 없음으로 간주해 401 챌린지를 반환한다."""
    settings = Settings(
        mcp_transport="http",
        mcp_public_url="https://mcp.example.com/mcp",
        allow_anonymous_clients=False,
    )

    async with _create_http_client(
        monkeypatch=monkeypatch, settings=settings, tmp_path=tmp_path
    ) as client:
        res = await client.post(
            "/mcp",
            headers={
                "Accept": "application/json, text/event-stream",
                **blank_headers,
            },
            json=_init_payload(),
        )
        assert res.status_code == 401
        assert "WWW-Authenticate" in res.headers


async def test_requests_with_credentials_or_anonymous_enabled_bypass_401(
    monkeypatch: MonkeyPatch, tmp_path: Path
) -> None:
    """API Key·Bearer 헤더가 있거나 익명 허용 시 401 챌린지를 건너뛰고 MCP 계층으로 진입한다."""

    # 케이스 A: X-API-Key 보유 시 initialize 정상 응답 (200 OK)
    settings_with_key = Settings(
        mcp_transport="http",
        allow_anonymous_clients=False,
        client_api_keys={"test-partner-valid": "partner_app"},
    )

    async with _create_http_client(
        monkeypatch=monkeypatch, settings=settings_with_key, tmp_path=tmp_path
    ) as client:
        res = await client.post(
            "/mcp",
            headers={
                "X-API-Key": "test-partner-valid",
                "Accept": "application/json, text/event-stream",
            },
            json=_init_payload(),
        )

        assert res.status_code == 200, res.text
        assert "mcp-session-id" in res.headers

    # 케이스 B: Authorization 헤더 보유 시 401 챌린지 통과 (서명 검증은 AccessControlMiddleware가 담당)
    async with _create_http_client(
        monkeypatch=monkeypatch, settings=settings_with_key, tmp_path=tmp_path
    ) as client:
        res = await client.post(
            "/mcp",
            headers={
                "Authorization": "Bearer dummy-jwt-token",
                "Accept": "application/json, text/event-stream",
            },
            json=_init_payload(),
        )
        assert res.status_code != 401

    # 케이스 C: allow_anonymous_clients=True일 때 무헤더 initialize 정상 통과
    settings_anonymous = Settings(
        mcp_transport="http",
        allow_anonymous_clients=True,
    )
    async with _create_http_client(
        monkeypatch=monkeypatch, settings=settings_anonymous, tmp_path=tmp_path
    ) as client:
        res = await client.post(
            "/mcp",
            headers={"Accept": "application/json, text/event-stream"},
            json=_init_payload(),
        )
        assert res.status_code == 200
