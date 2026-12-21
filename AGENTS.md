# AGENTS.md — mcp-terrarium Architecture & Self-Evolution Rules

이 문서는 `mcp-terrarium` 서버에서 코드를 수정하거나 새로운 MCP 프리미티브(`@tool`, `@resource`, `@prompt`)를 탐색·생성·검증·승격·수정할 때 AI 에이전트와 개발자가 반드시 준수해야 하는 최상위 규약입니다.

---

## 1. 디렉터리 구조 및 계층 경계

```text
server/
├── pyproject.toml
├── data/                                   # SQLite WAL + FTS5 도구 레지스트리 DB (Git 제외)
├── sandbox/                                # 검증 전 초안 JSON 격리 영역 (<scope_parts>/<draft_id>.json, Git 제외)
└── src/
    └── server/
        ├── main.py                         # 실행 진입점 (truststore, load_dotenv, 로깅, 서버 기동)
        ├── server.py                       # FastMCP 조립 루트 (build_mcp_server, 커스텀 공개 라우트, HTTP ASGI 미들웨어)
        ├── core/
        │   ├── config.py                   # Pydantic Settings (환경 변수, 경로, 인증·프록시 정책)
        │   ├── domain.py                   # 권한 도메인·액션·툴셋·기본 허용 정책 단일 원천
        │   ├── constants.py                # ALLOWED_*, BASE_ALLOWED_PERMISSIONS, OAUTH_ADVERTISED_SCOPES, 경로·헤더 상수
        │   ├── _access_types.py            # [자동 생성] Permission, BasePermission, ToolsetDomain (수동 수정 금지)
        │   ├── container.py                # AppContainer, @repository, @service, scan_packages, resolve_bean
        │   ├── context.py                  # AccessContext, ContextVar 바인딩, HTTP 입구 정규화·IP 추출, 권한 및 스코프 관리
        │   ├── decorator.py                # PrimitiveSpec, @tool/@resource/@prompt, register_primitives, register_module
        │   ├── lifespans.py                # 기반 인프라 등록, DB/스펙 동기화, AccessDep/SpecMapDep
        │   ├── middleware.py               # AccessControlMiddleware(RPC) + HTTP 401 디스커버리 ASGI 미들웨어
        │   ├── exceptions.py               # tool_boundary, 도메인 정책 예외 (DomainPolicyError)
        │   └── logging.py                  # stderr 전용 로거 설정
        ├── repositories/
        │   └── tool_repository.py          # @repository: SQLAlchemy 2.0 Async + SQLite FTS5 레지스트리 (전문 검색/BM25)
        ├── scripts/
        │   └── gen_access_types.py         # domain.py 기반 Literal 타입 생성기 (uv run gen_access)
        ├── services/
        │   ├── <domain>/                   # 도구 구현에 사용되는 비즈니스 서비스 로직 (도메인별 분리)
        │   └── terrarium/
        │       └── evolution_services.py   # @service: AST 검증, 격리 서브프로세스, 승격 모듈 렌더링·원본 추출·롤백
        └── primitives/
            ├── tools/
            │   ├── terrarium.py            # 메타 도구 (search_tools, execute_tool, get_tool_source, stage/verify/promote)
            │   ├── time.py                 # 개발자 직접 생성 도구 (get_time)
            │   └── generated/              # [직접 수정 금지] 파이프라인 승격 도구 전용 패키지 (Git 제외)
            │       ├── _global/            # owner_scope = None (전 클라이언트 공용)
            │       └── <client_id>/
            │           ├── _shared/        # owner_scope = "<client_id>" (클라이언트 또는 anon_<hash> 전용)
            │           └── <tenant_id>/    # owner_scope = "<client_id>:<tenant_id>" (테넌트 전용)
            ├── resources/
            │   └── rules.py                # terrarium://rules/agents (본 문서 반환)
            └── prompts/
```

- **계층 책임 분리:**
  - `primitives/`: 얇은 MCP 어댑터입니다. 입력 검증, 의존성 주입(`AccessDep`, `SpecMapDep`, `Depends(resolve_bean(...))`), 서비스 호출, 응답 포맷팅만 담당합니다.
  - `services/`: 비즈니스 로직 및 오케스트레이션 계층입니다.
  - `repositories/`: 영속 저장소(SQLAlchemy Async / SQLite FTS5) 접근 계층입니다.
- **`generated/` 직접 수정 금지:** 에이전트는 `src/server/primitives/tools/generated/` 아래에 파일을 직접 생성·수정할 수 없습니다. 반드시 아래 자기 진화 파이프라인을 거쳐야 합니다.
- **전역 싱글톤 금지:** `@repository`, `@service` 클래스 하단에 전역 인스턴스(`foo = Foo()`)를 두지 않습니다. `scan_packages()` 시점에 DB 파일이 의도치 않게 생성되는 것을 막기 위함입니다.

---

## 2. 자기 진화 파이프라인 (Search → Stage → Verify → Promote / Update)

새로운 기능 요청이나 기존 `generated` 도구 수정 요청을 처리할 때는 반드시 아래 순서를 따릅니다.

1. **기존 도구 탐색 (`search_tools`)**
   - 새 도구를 만들기 전에 먼저 FTS5 레지스트리를 검색합니다.
   - 적합한 도구가 있으면 새로 만들지 않고 **`execute_tool(tool_name, arguments)`**로 실행합니다.
   - 기존 `generated` 도구의 동작이 요구사항과 다르다면 5번 수정 절차(`get_tool_source`)로 넘어갑니다.
2. **초안 등록 (`stage_tool_draft`)**
   - 일치하는 도구가 없거나 기존 도구를 수정할 때 `tool_name`, `description`, `code`, `test_cases`, `required_permissions`를 제출해 `sandbox/`에 초안 JSON을 저장합니다(`status="staged"`).
   - `test_cases`는 `[{"args": {...}, "expected": ..., "expect_error": false}]` 형식이며, 최소한 정상 케이스와 예외/경계 케이스를 함께 포함합니다.
   - `required_permissions`를 생략하면 기본값 `()`를 사용합니다.
   - 코어 도구(`toolset != "generated"`) 또는 타 소유 영역(`owner_scope`)이 이미 선점한 이름(`staged`/`verified`/`promoted`)은 덮어쓸 수 없습니다.
   - **기존 운영 도구 보존(`is_live_update`):** 동일 `owner_scope`에 이미 `status == "promoted"`인 도구가 존재하면, 재승격(`promote_tool`) 성공 전까지 DB 상태와 FTS5 인덱스를 덮어쓰지 않고 기존 `v1`을 계속 검색·실행 가능하게 유지합니다.
3. **격리 샌드박스 검증 (`verify_tool_sandbox`)**
   - 해시 무결성과 AST 보안 감사를 재수행한 뒤, 격리 자식 프로세스(`python -I -S`, 최소 환경변수, 타임아웃 제한)에서 `test_cases`와 JSON-RPC 직렬화 가능 여부를 검증합니다.
   - 통과 시 초안 JSON의 상태가 `status="verified"`로 전이됩니다.
   - 기존 `promoted` 도구의 수정본 검증 중(통과·실패 무관)에도 `is_live_update` 가드로 기존 DB 상태와 FTS5 인덱스를 덮어쓰지 않습니다.
4. **운영 승격 및 즉시 반영 (`promote_tool`)**
   - `verified` 상태 및 소스 해시 일치를 재검증한 뒤, 메타데이터(`name`, `description`, `permissions`)를 **`!r`(`repr`) 직렬화**해 `@tool(...)` 모듈로 렌더링하고 디스크 기록 전 `ast.parse()`로 전체 문법을 검사합니다.
   - 기존 파일이 있으면 덮어쓰기 전에 이전 `.py` 내용, `sys.modules[module_name]`, `spec_map[f"tool:{tool_name}"]`을 백업하고 `importlib.invalidate_caches()`를 호출한 뒤 기록·`register_module()`로 핫 리로드합니다.
   - 등록 성공 시에만 DB/FTS5에 `status="promoted"`로 반영합니다.
   - **실패 시 완전 롤백:** 신규 생성 실패 시 새 파일과 `sys.modules` 항목을 삭제하고, 기존 도구 덮어쓰기 실패 시 백업해 둔 파일·`sys.modules`·`spec_map`을 모두 원복해 기존 `v1`과 다음 서버 기동을 보호합니다.
5. **기존 `generated` 도구 수정 (`get_tool_source` → 재스테이징 → 검증 → 승격)**
   - 별도 `update_tool`을 두지 않고 기존 파이프라인(2 → 3 → 4단계)을 그대로 재사용합니다.
   - `get_tool_source(tool_name)`는 `toolset == "generated"`, `status == "promoted"`, `owner_scope == ctx.default_write_scope` 조건을 모두 만족할 때만 허용됩니다. 코어 도구 소스 노출 및 타 소유 스코프 조회는 차단됩니다.
   - 반환되는 `code`는 `_strip_generated_wrapper()`로 자동 부착된 헤더(`# Auto-generated...`, `# owner scope:...`, `from server.core.decorator import tool`)와 `@tool(...)` 데코레이터를 제거한 순수 함수 코드입니다.
   - 수정 후 다시 `stage_tool_draft`에 제출할 때도 `@tool(...)` 데코레이터와 자동 생성 헤더를 붙이지 않습니다.
   - **권한 보존 주의:** `required_permissions`의 기본값이 `()`이므로, 기존 권한을 의도적으로 해제·축소하는 경우가 아니라면 `get_tool_source`가 반환한 `required_permissions`를 누락 없이 그대로 `stage_tool_draft`에 넘깁니다.

---

## 3. 인증, `AccessContext`, 3계층 소유 스코프

단일 **`AccessContext` / `AccessDep`** 모델을 사용합니다.

- **필드:** `user_id: str`, `client_id: str | None`, `tenant_id: str | None`, `permissions: frozenset[str]`, `active_toolsets: frozenset[str] | None`
- **불변식:** `user_id`는 빈 값일 수 없으며, `tenant_id`는 `client_id` 없이 단독 존재할 수 없습니다.
- **3계층 `owner_scope` 및 가시성:**
  - `None` (`generated/_global/`): 모든 클라이언트·테넌트 공용
  - `"<client_id>"` (`generated/<client_id>/_shared/`): 해당 클라이언트 또는 익명 IP(`anon_<12hex>`) 전용
  - `"<client_id>:<tenant_id>"` (`generated/<client_id>/<tenant_id>/`): 해당 클라이언트 내부 특정 테넌트 전용
- **쓰기 스코프:** 도구 초안 등록·승격·원본 조회는 항상 `ctx.default_write_scope`를 사용합니다. `tenant_id=None`인 익명 요청도 차단하지 않고 `anon_<hash>` 스코프에 격리해 생성합니다.
- **입구 정규화 우선순위:**
  1. `stdio`: `AccessContext.dev_default()` (`client_id="local"`, `permissions={DEV_DEFAULT_PERMISSIONS}`)
  2. OIDC / JWT (`Authorization: Bearer`): 검증 실패·만료·빈 `sub`는 익명으로 폴백하지 않고 즉시 차단
  3. API Key (`X-API-Key`): 서버 허용 권한(`client_api_permissions`)과 요청 `X-Permissions` 헤더의 교집합만 허용(권한 상승 차단)
  4. 익명(`allow_anonymous_clients=True`): `user_id="anonymous"`, `tenant_id=None` 고정(헤더 스푸핑 무시). 소켓 IP 기반 식별이며, `trust_proxy_headers=True`이고 직결 IP가 `trusted_proxy_cidrs`에 속할 때만 `X-Forwarded-For` 역순 탐색. IP 확인 불가(`"unknown"`) 시 차단.
- **네이밍 권장:** `client_id`는 Windows/Python 패키지 임포트 호환을 위해 가능하면 `snake_case`(예: `shop_app`)