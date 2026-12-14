from server.core.context import AccessContext
from server.core.decorator import PrimitiveSpec
from server.repositories.tool_repository import ToolRecord, ToolRepository


async def test_search_accessible_3tier_scope_isolation(repo: ToolRepository) -> None:
    """글로벌, 클라이언트 공용, 테넌트 전용 도구가 요청자 컨텍스트에 따라 정확히 격리 조회된다."""
    records = [
        ToolRecord(
            name="get_time",
            description="현재 시간 조회",
            toolset="default",
            permissions=("general:read",),
            owner_scope=None,
            module_path="server.tools.generated._global.time",
        ),
        ToolRecord(
            name="get_time_client",
            description="현재 시간 조회 - 특정 클라이언트 소속 도구",
            toolset="default",
            permissions=("general:read",),
            owner_scope="test-app",
            module_path="server.tools.generated.test-app._shared.time",
        ),
        ToolRecord(
            name="get_time_tenant",
            description="현재 시간 조회 - test_tenant 테넌트 전용 도구",
            toolset="default",
            permissions=("general:read",),
            owner_scope="test-app:test_tenant",
            module_path="server.tools.generated.test-app.test_tenant.time",
        ),
        ToolRecord(
            name="get_time_other_tenant",
            description="현재 시간 조회 - other_tenant 테넌트 전용 도구",
            toolset="default",
            permissions=("general:read",),
            owner_scope="test-app:other_tenant",
            module_path="server.tools.generated.test-app.other_tenant.time",
        ),
    ]

    for rec in records:
        await repo.upsert_record(rec)

    # 외부 익명 사용자: 글로벌 도구만 조회 가능
    anon_ctx = AccessContext(
        user_id="anonymous",
        client_id="anon_12345678",
        permissions=frozenset({"general:read"}),
    )
    anon_names = {
        r.name
        for r in await repo.search_accessible(
            "도구 조회 현시간 조회", anon_ctx, limit=10
        )
    }
    assert anon_names == {"get_time"}

    # 특정 클라이언트 소속 (테넌트 X)
    client_ctx = AccessContext(
        user_id="tester",
        client_id="test-app",
        tenant_id=None,
        permissions=frozenset({"general:read"}),
    )
    client_names = {
        r.name
        for r in await repo.search_accessible(
            "도구 조회 현시간 조회", client_ctx, limit=10
        )
    }

    assert client_names == {"get_time", "get_time_client"}

    # 특정 클라이언트 + 테넌트
    tenant_ctx = AccessContext(
        user_id="tester",
        client_id="test-app",
        tenant_id="test_tenant",
        permissions=frozenset({"general:read"}),
    )
    tenant_names = {
        r.name
        for r in await repo.search_accessible(
            "도구 조회 현시간 조회", tenant_ctx, limit=10
        )
    }

    assert tenant_names == {"get_time", "get_time_client", "get_time_tenant"}


async def test_sync_from_specs_deprecates_removed_tools(repo: ToolRepository) -> None:
    """스펙에서 제거된 도구는 deprecated 처리되고 FTS5 검색 인덱스에서 제외된다."""
    spec_v1 = {
        "tool:alpha_tool": PrimitiveSpec(
            kind="tool",
            name="alpha_tool",
            description="알파 테스트 도구",
            module_path="server.tools.alpha",
        ),
        "tool:beta_tool": PrimitiveSpec(
            kind="tool",
            name="beta_tool",
            description="베타 테스트 도구",
            module_path="server.tools.beta",
        ),
    }
    await repo.sync_from_specs(spec_v1)

    # beta 제거 후 재동기화
    spec_v2 = {"tool:alpha_tool": spec_v1["tool:alpha_tool"]}
    await repo.sync_from_specs(spec_v2)

    ctx = AccessContext.dev_default()
    found = {r.name for r in await repo.search_accessible("테스트 도구", ctx, limit=10)}
    assert found == {"alpha_tool"}

    beta_record = await repo.get_record("beta_tool")
    assert beta_record is not None
    assert beta_record.status == "deprecated"
