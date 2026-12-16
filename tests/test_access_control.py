from typing import Any, Protocol

import pytest
from fastmcp import Client, FastMCP
from fastmcp.exceptions import McpError, ToolError
from fastmcp.server.auth import AccessToken

from server.core.config import Settings
from server.core.constants import (
    BASE_ALLOWED_PERMISSIONS,
    DEV_DEFAULT_CLIENT_ID,
    DEV_DEFAULT_USER_ID,
)
from server.core.context import AccessContext, get_access_context
from server.core.decorator import PrimitiveSpec, _infer_owner_scope  # type: ignore
from server.core.middware import AccessControlMiddleware  # type: ignore


class MockJWTVerifier:
    """외부 JWKS HTTP 호출 없이 토큰 문자열에 따라 AccessToken을 반환하는 테스트용 검증기"""

    def __init__(self, tokens: dict[str, AccessToken]) -> None:
        self._tokens = tokens

    async def verify_token(self, token: str) -> AccessToken | None:
        return self._tokens.get(token)


def _build_isolated_mcp(verifier: MockJWTVerifier | None = None) -> FastMCP:
    """미들웨어 인증 정규화 및 시야/시행 통제 검증용 인메모리 테스트 서버"""
    spec_map: dict[str, PrimitiveSpec] = {}
    mcp = FastMCP(name="test-terrarium", mask_error_details=False)

    # 공용 읽기 도구
    @mcp.tool(name="getself")
    async def getself() -> dict[str, Any]:
        ctx = get_access_context()
        return {
            "user_id": ctx.user_id,
            "client_id": ctx.client_id,
            "tenant_id": ctx.tenant_id,
            "permissions": tuple(sorted(ctx.permissions)),
        }

    spec_map["tool:getself"] = PrimitiveSpec(
        kind="tool",
        name="getself",
        permissions=("general:read",),
        toolset="default",
        owner_scope=None,
    )

    # 테넌트 격리 도구
    @mcp.tool(name="tenant_test_secret")
    async def tenant_test_secret() -> str:
        ctx = get_access_context()
        ctx.check_access(spec_map["tool:tenant_test_secret"])
        return "tenant_test_data"

    spec_map["tool:tenant_test_secret"] = PrimitiveSpec(
        kind="tool",
        name="tenant_test_secret",
        permissions=("terrarium:read",),
        toolset="terrarium",
        owner_scope="test_app:tenant_test",
    )

    # 권한 delete 도구
    @mcp.tool(name="delete")
    async def delete() -> str:
        ctx = get_access_context()
        ctx.check_access(spec_map["tool:delete"])
        return "deleted"

    spec_map["tool:delete"] = PrimitiveSpec(
        kind="tool",
        name="delete",
        permissions=("terrarium:delete",),
        toolset="terrarium",
        owner_scope=None,
    )

    mcp.add_middleware(AccessControlMiddleware(spec_map, verifier=verifier))
    return mcp


class HttpEnvConfigurator(Protocol):
    """configure_http_env 픽스처가 반환하는 설정 주입 함수 계약"""

    def __call__(
        self, *, settings: Settings, headers: dict[str, str] | None = None
    ) -> None: ...


@pytest.fixture
def configure_http_env(monkeypatch: pytest.MonkeyPatch) -> HttpEnvConfigurator:
    """테스트별로 Settings와 HTTP 요청 헤더를 주입하는 헬퍼 픽스처"""

    def _apply(*, settings: Settings, headers: dict[str, str] | None = None) -> None:
        raw_headers = headers or {}
        monkeypatch.setattr("server.core.config.get_settings", lambda: settings)
        monkeypatch.setattr("server.core.context.get_settings", lambda: settings)
        monkeypatch.setattr("server.core.lifespans.get_settings", lambda: settings)
        monkeypatch.setattr("server.core.middware.get_settings", lambda: settings)

        monkeypatch.setattr(
            "server.core.middware.get_http_headers", lambda: raw_headers
        )
        monkeypatch.setattr("server.core.context.get_http_headers", lambda: raw_headers)

    return _apply


async def test_jwt_bearer_auth_passes_and_filters_tools(
    configure_http_env: HttpEnvConfigurator,
) -> None:
    """유효한 Bearer JWT 요청은 검증기를 통과해 테넌트 스코프와 스코프 권한대로 노출된다."""
    valid_token = AccessToken(
        token="valid-jwt",
        client_id="test_app",
        scopes=["general:read", "terrarium:read"],
        claims={
            "sub": "tester",
            "client_id": "test_app",
            "tenant_id": "tenant_test",
        },
    )

    verifier = MockJWTVerifier({"valid-jwt": valid_token})
    settings = Settings(mcp_transport="http", oauth_issuer="https://auth.example.com")
    configure_http_env(settings=settings, headers={"Authorization": "Bearer valid-jwt"})

    mcp = _build_isolated_mcp(verifier=verifier)
    async with Client(mcp) as client:
        tools = await client.list_tools()
        visible_names = {t.name for t in tools}

        assert visible_names == {"getself", "tenant_test_secret"}
        assert "delete" not in visible_names

        res = await client.call_tool("getself", {})
        assert res.data == {
            "user_id": "tester",
            "client_id": "test_app",
            "tenant_id": "tenant_test",
            "permissions": ["general:read", "terrarium:read"],
        }


async def test_invalid_jwt_bearer_token_is_blocked(
    configure_http_env: HttpEnvConfigurator,
) -> None:
    """위조되거나 만료된 Bearer 토큰은 익명 폴백 없이 즉시 차단된다."""
    verifier = MockJWTVerifier({})
    settings = Settings(
        mcp_transport="http",
        oauth_issuer="https://auth.example.com",
        allow_anonymous_clients=True,
    )
    configure_http_env(
        settings=settings, headers={"Authorization": "Bearer invalid-jwt"}
    )

    mcp = _build_isolated_mcp(verifier=verifier)
    with pytest.raises((McpError, ToolError, PermissionError)):
        async with Client(mcp) as client:
            await client.list_tools()


async def test_api_key_auth_applies_delegation_and_permission_cap(
    configure_http_env: HttpEnvConfigurator,
) -> None:
    """X-API-Key 인증 시 위임 헤더를 반영하되, 서버 설정 권한 상한선(교집합)을 초과할 수 없다."""
    settings = Settings(
        mcp_transport="http",
        client_api_keys={"test-partner-live": "partner_app"},
        client_api_permissions={
            "partner_app": ["general:read", "terrarium:read"],
        },
    )

    configure_http_env(
        settings=settings,
        headers={
            "X-API-Key": "test-partner-live",
            "X-User-ID": "test_partner",
            "X-Tenant-ID": "tenant_test_partner",
            # terrarium:delete 권한 상승 시도 -> 교집합 제한으로 무시되어야 함
            "X-Permissions": "general:read,terrarium:delete",
        },
    )

    mcp = _build_isolated_mcp(verifier=None)
    async with Client(mcp) as client:
        tools = await client.list_tools()
        visible_names = {t.name for t in tools}

        assert visible_names == {"getself"}
        # tenant_test 전용 도구는 tenant_test_partner에게 보이지 않음
        assert "tenant_test_secret" not in visible_names
        assert "delete" not in visible_names

        res = await client.call_tool("getself", {})
        print(res.data)
        assert res.data == {
            "user_id": "test_partner",
            "client_id": "partner_app",
            "tenant_id": "tenant_test_partner",
            "permissions": ["general:read"],
        }


async def test_anonymous_request(configure_http_env: HttpEnvConfigurator) -> None:
    """익명 접속 허용 시 IP 해시 client_id를 부여하고 X-User-ID 스푸핑을 차단한다."""
    settings = Settings(
        mcp_transport="http",
        allow_anonymous_clients=True,
        trust_proxy_headers=True,
        # anonymous_permissions=("general:read",),
    )

    configure_http_env(
        settings=settings,
        headers={
            "X-Forwarded-For": "203.0.113.55, 10.0.0.1",
            "X-User-ID": "spoofed_admin",  # 익명 요청에서 무시되어야 함
        },
    )

    mcp = _build_isolated_mcp(verifier=None)
    async with Client(mcp) as client:
        tools = await client.list_tools()
        assert {t.name for t in tools} == {"getself"}

        res = await client.call_tool("getself", {})
        print(res.data)
        assert res.data["user_id"] == "anonymous"
        assert res.data["client_id"] is not None
        assert res.data["client_id"].startswith("anon_")
        assert len(res.data["client_id"]) == len("anon_") + 12
        assert res.data["tenant_id"] is None
        assert res.data["permissions"] == sorted(BASE_ALLOWED_PERMISSIONS)


async def test_anonymous_request_blocked_when_disabled(
    configure_http_env: HttpEnvConfigurator,
) -> None:
    """익명 접속이 비활성화(기본값)된 경우 토큰·키 없는 요청은 차단된다."""
    settings = Settings(
        mcp_transport="http",
        allow_anonymous_clients=False,
    )
    configure_http_env(settings=settings, headers={})

    mcp = _build_isolated_mcp(verifier=None)
    with pytest.raises(McpError):
        async with Client(mcp) as client:
            await client.list_tools()


async def test_stdio_transport_binds_dev_default_context(
    configure_http_env: HttpEnvConfigurator,
) -> None:
    """로컬 stdio 모드에서는 HTTP 헤더 없이도 dev_default 전체 권한으로 동작한다."""
    settings = Settings(mcp_transport="stdio")
    configure_http_env(settings=settings, headers={})

    mcp = _build_isolated_mcp(verifier=None)
    async with Client(mcp) as client:
        tools = await client.list_tools()
        # Global 도구(getself, delete)는 모두 노출되고, 타 클라이언트 전용 도구는 비노출
        assert {t.name for t in tools} == {"getself", "delete"}

        res = await client.call_tool("getself", {})
        assert res.data["user_id"] == DEV_DEFAULT_USER_ID
        assert res.data["client_id"] == DEV_DEFAULT_CLIENT_ID


def test_access_context_invariants() -> None:
    """tenant_id 단독 존재 및 빈 user_id 금지 불변식 검증"""
    with pytest.raises(ValueError, match="user_id"):
        AccessContext(user_id="     ")
    with pytest.raises(ValueError, match="client_id"):
        AccessContext(user_id="test", client_id=None, tenant_id="test_tenant")


def test_visible_and_write_scopes_hierarachy() -> None:
    """글로벌(None) -> 클라이언트(client_id) -> 테넌드(client_id:tenant_id) 스코프 계산 검증"""
    global_ctx = AccessContext(user_id="test", client_id=None, tenant_id=None)
    assert global_ctx.visible_scopes == frozenset({None})
    assert global_ctx.default_write_scope is None

    client_ctx = AccessContext(user_id="test", client_id="test_cli", tenant_id=None)
    assert client_ctx.visible_scopes == frozenset({None, "test_cli"})
    assert client_ctx.default_write_scope == "test_cli"

    tenant_ctx = AccessContext(
        user_id="test", client_id="test_cli", tenant_id="test_tenant"
    )
    assert tenant_ctx.visible_scopes == frozenset(
        {None, "test_cli", "test_cli:test_tenant"}
    )
    assert tenant_ctx.default_write_scope == "test_cli:test_tenant"


def test_get_access_context_api_key_and_anonymous_ip_isolation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """API Key 클라이언트는 X-Tenant-ID를 수용하고, 익명 클라이언트는 IP 해시로 격리되며 위조 헤더를 무시한다."""
    test_settings = Settings(
        mcp_transport="http",
        client_api_keys={"test-key": "test_cli"},
        allow_anonymous_clients=True,
        trust_proxy_headers=False,
    )

    monkeypatch.setattr("server.core.context.get_settings", lambda: test_settings)
    monkeypatch.setattr("server.core.middware.get_access_token", lambda: None)

    # 유효한 API Key + 테넌트 헤더 전달
    monkeypatch.setattr(
        "server.core.context.get_http_headers",
        lambda: {
            "x-api-key": "test-key",
            "x-tenant-id": "test_tenant",
            "x-user-id": "test",
            "x-toolsets": "terrarium,generated",
        },
    )
    trusted = get_access_context()
    assert trusted.client_id == "test_cli"
    assert trusted.tenant_id == "test_tenant"
    assert trusted.user_id == "test"
    assert trusted.active_toolsets == frozenset({"terrarium", "generated"})

    # 키 없는 외부 클라이언트: X-Tenant-ID와 X-Forwarded-For 위조 헤더를 보내도 무시됨
    monkeypatch.setattr(
        "server.core.context.get_http_headers",
        lambda: {"x-tenant-id": "test_tanent", "x-forwarded-for": "1.2.3.4"},
    )

    anon = get_access_context()
    assert anon.client_id is not None and anon.client_id.startswith("anon_")
    assert anon.tenant_id is None
    assert anon.user_id == "anonymous"


def test_infer_owner_scope_from_module_path() -> None:
    """generated 하위 패키지 경로에서 owner_scope 추론 검증"""
    assert _infer_owner_scope("server.tools.terrarium") is None
    assert _infer_owner_scope("server.tools.generated._global.currency") is None
    assert (
        _infer_owner_scope("server.tools.generated.test_cli._shared.test") == "test_cli"
    )
    assert (
        _infer_owner_scope("server.tools.generated.test_cli.test_tanent.test")
        == "test_cli:test_tanent"
    )
