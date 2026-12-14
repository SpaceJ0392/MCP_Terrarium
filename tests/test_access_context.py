import pytest

from server.core.config import Settings
from server.core.context import AccessContext, get_access_context
from server.core.decorator import _infer_owner_scope  # type: ignore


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
    monkeypatch.setattr("server.core.context.get_access_token", lambda: None)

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
