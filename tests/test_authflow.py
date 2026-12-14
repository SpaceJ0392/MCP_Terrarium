import httpx
from fastmcp.server.auth import AccessToken, TokenVerifier
from pydantic import AnyHttpUrl

from server.server import build_mcp_server


class MockTokenVerifier(TokenVerifier):
    def __init__(
        self,
        tokens: dict[str, AccessToken],
        base_url: AnyHttpUrl | str | None = None,
        required_scopes: list[str] | None = None,
        resource_base_url: AnyHttpUrl | str | None = None,
    ):
        super().__init__(base_url, required_scopes, resource_base_url)
        self._tokens = tokens


def _init_payload() -> dict[str, object]:
    return {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protoocolVersion": "2025-03-26",
            "capabilities": {},
            "clientInfo": {"name": "pytest", "version": "'0.1.0"},
        },
    }


async def test_auth_pipeline() -> None:
    verifier = MockTokenVerifier(
        {
            "test-token": AccessToken(
                token="test-token",
                client_id="tester",
                scopes=["time:read"],
                claims={"sub": "tester", "tenant_id": "test_tenant"},
            )
        }
    )

    mcp = build_mcp_server(auth_override=verifier)
    app = mcp.http_app()
    base_headers = {
        "Accept": "application/json, text/event-stream",
        "Content-Type": "application/json",
    }

    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            ...
