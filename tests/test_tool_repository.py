from server.core.context import AccessContext
from server.core.decorator import PrimitiveSpec
from server.repositories.tool_repository import ToolRecord, ToolRepository


async def test_search_accessible_underscore_partial_matching(
    repo: ToolRepository,
) -> None:
    """언더스코어(_)로 구분된 도구 이름의 중간·접미 토큰 검색, 접두사 매칭, BM25 순위 및 스코프 격리를 검증한다."""
    # description에는 의도적으로 영문 토큰(settlement, report, csv, header)을 넣지 않아
    # 오직 name 컬럼의 FTS5 토큰화 결과만으로 매칭되는지 검증한다.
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

    ctx = AccessContext(
        user_id="tester",
        client_id="test-app",
        tenant_id="other_tenant",
        permissions=frozenset({"general:read"}),
    )

    ctx_time = AccessContext(
        user_id="tester",
        client_id="test-app",
        tenant_id="test_tenant",
        permissions=frozenset({"general:read"}),
    )

    # 1. 중간·접미 단일 토큰 매칭 + 타 테넌트 스코프 격리 유지 확인
    by_middle = await repo.search_accessible("time", ctx, limit=10)
    assert {r.name for r in by_middle} == {
        "get_time_other_tenant",
        "get_time_client",
        "get_time",
    }

    by_suffix = await repo.search_accessible("tenant", ctx_time, limit=10)
    assert {r.name for r in by_suffix} == {"get_time_tenant"}

    # 2. 분리된 하위 토큰의 접두사(prefix) 와일드카드 매칭 확인
    by_prefix = await repo.search_accessible("client", ctx_time, limit=10)
    assert {r.name for r in by_prefix} == {"get_time_client"}

    # 3. snake_case 복합어 입력 시 인접 구문("get_time_tenant")이 일치하는 도구가 BM25 최상단에 정렬되는지 확인
    by_snake = await repo.search_accessible("get_time_tenant", ctx_time, limit=10)
    ranked_names = [r.name for r in by_snake]
    assert set(ranked_names) == {"get_time_tenant", "get_time", "get_time_client"}
    assert ranked_names[0] == "get_time_tenant"


def test_build_fts_query_tokenization() -> None:
    """_build_fts_query가 snake_case 구문 부스팅과 특수문자 정제를 올바르게 수행하는지 검증한다."""
    assert (
        ToolRepository._build_fts_query("time_client")  # type: ignore
        == '"time client" OR "time"* OR "client"*'
    )
    assert ToolRepository._build_fts_query("___") == ""  # type: ignore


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
