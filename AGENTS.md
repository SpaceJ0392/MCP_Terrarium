# AGENTS.md — mcp-terrarium Architecture & Self-Evolution Rules

이 문서는 `mcp-terrarium` 서버에서 코드를 수정하거나 새로운 MCP 프리미티브(`@tool`, `@resource`, `@prompt`)를 탐색·생성·검증·승격할 때 AI 에이전트와 개발자가 반드시 준수해야 하는 최상위 규약입니다.

---

## 1. 디렉터리 구조 및 계층 경계

```text
server/
├── pyproject.toml
├── data/                                   # SQLite WAL + FTS5 도구 레지스트리 DB
├── sandbox/                                # 검증 전 초안 JSON 격리 영역 (<scope_parts>/<draft_id>.json)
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
        │   ├── exceptions.py               # tool_boundary, 도메인 정책 예외
        │   └── logging.py                  # stderr 전용 로거 설정
        ├── repositories/
        │   └── tool_repository.py          # @repository: SQLAlchemy 2.0 Async + SQLite (도구 벡터 DB)
        FTS5 레지스트리
        ├── scripts/
        │   ├── gen_access_types.py         # domain.py 기반 Literal 타입 생성기 (uv run gen-types)
        ├── services/
        │   ├── <domain>/                   # 도구 구현에 사용되는 비즈니스 서비스 로직 (도메인별 분리)
        │   └── terrarium/
        │       └── evolution_services.py   # @service: AST 검증, 격리 서브프로세스, 승격 모듈 렌더링
        └── primitives/
            ├── tools/
            │   ├── terrarium.py            # 메타 도구 (search_tools, execute_tool, stage/verify/promote)
            │   ├── time.py                 # 개발자 직접 생성 도구 (get_time)
            │   └── generated/              # [직접 수정 금지] 파이프라인 승격 도구 전용 패키지
            │       ├── _global/            # owner_scope = None (전 클라이언트 공용)
            │       └── <client_id>/
            │           ├── _shared/        # owner_scope = "<client_id>" (클라이언트 또는 anon_<hash> 전용)
            │           └── <tenant_id>/    # owner_scope = "<client_id>:<tenant_id>" (테넌트 전용)
            ├── resources/
            │   └── rules.py                # terrarium://rules/agents (본 문서 반환)
            └── prompts/
```

* **계층 책임 분리:**
  * `primitives/`: 얇은 MCP 어댑터입니다. 입력 검증, 의존성 주입(`AccessDep`, `SpecMapDep`, `Depends(resolve_bean(...))`), 서비스 호출, 응답 포맷팅만 담당합니다.
  * `services/`: 비즈니스 로직 및 오케스트레이션 계층입니다.
  * `repositories/`: 영속 저장소(SQLAlchemy Async / SQLite FTS5) 접근 계층입니다.
* **`generated/` 직접 수정 금지:** 에이전트는 `src/server/primitives/tools/generated/` 아래에 파일을 직접 생성·수정할 수 없습니다. 반드시 아래 자기 진화 파이프라인을 거쳐야 합니다.
* **전역 싱글톤 금지:** `@repository`, `@service` 클래스 하단에 전역 인스턴스(`foo = Foo()`)를 두지 않습니다. `scan_packages()` 시점에 DB 파일이 의도치 않게 생성되는 것을 막기 위함입니다.

---

## 2. 자기 진화 파이프라인 (Search → Stage → Verify → Promote)

새로운 기능 요청을 처리할 때는 반드시 아래 순서를 따릅니다.

1. **기존 도구 탐색 (`search_tools`)**
   * 새 도구를 만들기 전에 먼저 FTS5 레지스트리를 검색합니다.
   * 적합한 도구가 있으면 새로 만들지 않고 **`execute_tool(tool_name, arguments)`**로 실행합니다.
2. **초안 등록 (`stage_tool_draft`)**
   * 일치하는 도구가 없을 때만 `tool_name`, `description`, `code`, `test_cases`, `required_permissions`를 제출해 `sandbox/`에 초안 JSON을 저장합니다(`status="staged"`).
   * `test_cases`는 `[{"args": {...}, "expected": ..., "expect_error": false}]` 형식이며, 최소한 정상 케이스와 예외/경계 케이스를 함께 포함합니다.
   * `required_permissions`를 생략하면 기본값 `()`를 사용합니다.
   * 코어 도구(`toolset != "generated"`) 또는 타 소유 영역(`owner_scope`)이 이미 선점한 이름(`staged`/`verified`/`promoted`)은 덮어쓸 수 없습니다.
3. **격리 샌드박스 검증 (`verify_tool_sandbox`)**
   * 해시 무결성과 AST 보안 감사를 재수행한 뒤, 격리 자식 프로세스(`python -I -S`, 최소 환경변수, 타임아웃 제한)에서 `test_cases`와 JSON-RPC 직렬화 가능 여부를 검증합니다.
   * 통과 시 `status="verified"`로 전이됩니다.
4. **운영 승격 및 즉시 반영 (`promote_tool`)**
   * `verified` 상태 및 소스 해시 일치를 재검증한 뒤, 메타데이터(`name`, `description`, `permissions`)를 **`!r`(`repr`) 직렬화**해 `@tool(...)` 모듈로 렌더링하고 디스크 기록 전 `ast.parse()`로 전체 문법을 검사합니다.
   * `generated/<scope_parts>/<tool_name>.py` 및 `__init__.py` 체인을 생성한 뒤 `register_module()`로 핫 리로드하고 DB/FTS5에 `status="promoted"`로 반영합니다.
   * 런타임 등록 실패 시 새로 생성된 파일과 `sys.modules` 항목을 정리해 다음 서버 기동을 막지 않도록 합니다.

---

## 3. 인증, `AccessContext`, 3계층 소유 스코프

단일 **`AccessContext` / `AccessDep`** 모델을 사용합니다.

* **필드:** `user_id: str`, `client_id: str | None`, `tenant_id: str | None`, `permissions: frozenset[str]`, `active_toolsets: frozenset[str] | None`
* **불변식:** `user_id`는 빈 값일 수 없으며, `tenant_id`는 `client_id` 없이 단독 존재할 수 없습니다.
* **3계층 `owner_scope` 및 가시성:**
  * `None` (`generated/_global/`): 모든 클라이언트·테넌트 공용
  * `"<client_id>"` (`generated/<client_id>/_shared/`): 해당 클라이언트 또는 익명 IP(`anon_<12hex>`) 전용
  * `"<client_id>:<tenant_id>"` (`generated/<client_id>/<tenant_id>/`): 해당 클라이언트 내부 특정 테넌트 전용
* **쓰기 스코프:** 도구 초안 등록·승격은 항상 `ctx.default_write_scope`를 사용합니다. `tenant_id=None`인 익명 요청도 차단하지 않고 `anon_<hash>` 스코프에 격리해 생성합니다.
* **입구 정규화 우선순위:**
  1. `stdio`: `AccessContext.dev_default()` (`client_id="local"`, `permissions={DEV_DEFAULT_PERMISSIONS}`)
  2. OIDC / JWT (`Authorization: Bearer`): 검증 실패·만료·빈 `sub`는 익명으로 폴백하지 않고 즉시 차단
  3. API Key (`X-API-Key`): 서버 허용 권한(`client_api_permissions`)과 요청 `X-Permissions` 헤더의 교집합만 허용(권한 상승 차단)
  4. 익명(`allow_anonymous_clients=True`): `user_id="anonymous"`, `tenant_id=None` 고정(헤더 스푸핑 무시). 소켓 IP 기반 식별이며, `trust_proxy_headers=True`이고 직결 IP가 `trusted_proxy_cidrs`에 속할 때만 `X-Forwarded-For` 역순 탐색. IP 확인 불가(`"unknown"`) 시 차단.
* **네이밍 권장:** `client_id`는 Windows/Python 패키지 임포트 호환을 위해 가능하면 `snake_case`(예: `shop_app`)를 사용합니다.

---

## 4. 프리미티브 데코레이터 & 권한 규약

모든 MCP 프리미티브는 FastMCP 기본 데코레이터 대신 **`server.core.decorator`**의 `@tool`, `@resource`, `@prompt`를 사용합니다.

* **`@tool`:** `name`, `description`, `permissions: tuple[Permission, ...] = ()`, `toolset: ToolsetDomain = "default"`
  * 데코레이터에 `tenant_id`나 `owner_scope`를 하드코딩하지 않습니다. `generated/` 하위 모듈 경로에서 `_infer_owner_scope()`가 자동 추론합니다.
* **`@resource`:** `uri` 필수(RFC 6570 템플릿 가능), 부수 효과 없는 조회 전용, `toolset` 미사용
* **`@prompt`:** 재사용 가능한 프롬프트 템플릿 전용, `toolset` 미사용
* **권한·툴셋 단일 원천 (`core/domain.py`):**
  * 현재 허용 도메인: `terrarium`, `generated`, `general`
  * 현재 허용 액션: `read`, `write`, `delete`, `execute` (비표준 동사 및 미등록 권한 사용 금지)
  * 현재 허용 툴셋: `default`, `generated`, `terrarium`
  * `domain.py`를 수정한 뒤에는 반드시 **`uv run gen_access`**로 `core/_access_types.py`를 재생성합니다.
* **권한 상승 금지:** 도구 생성 시 `required_permissions`에는 요청자(`ctx.permissions`)가 이미 보유한 권한만 선언할 수 있습니다.

---

## 5. 생성 도구 코드 및 AST 보안 규칙

`stage_tool_draft` / `verify_tool_sandbox` / `promote_draft`에서 아래 조건을 위반하면 즉시 거부됩니다.

* **함수 이름:** `^[a-z][a-z0-9_]{2,48}$`
* **구조 필수 조건:**
  * 최상위 레벨에 `tool_name`과 이름이 같은 함수 **딱 1개**만 정의합니다(`async def` 권장).
  * LLM `inputSchema` 생성을 위해 모든 매개변수에 **타입 힌트**가 있어야 하며, **Docstring**이 필수입니다.
* **허용 임포트 화이트리스트 (`_ALLOWED_IMPORTS`):**
  * `base64`, `collections`, `datetime`, `decimal`, `functools`, `hashlib`, `itertools`, `json`, `math`, `re`, `statistics`, `typing`, `urllib.parse`, `uuid`
  * 상대 임포트(`from . import ...`) 및 화이트리스트 외 모듈(`os`, `sys`, `subprocess`, `pathlib`, `socket` 등) 금지
* **금지 내장 함수 (`_FORBIDDEN_CALLS`):**
  * `__import__`, `eval`, `exec`, `compile`, `open`, `getattr`, `setattr`, `delattr`, `globals`, `locals`, `vars`, `breakpoint`, `input`, `memoryview`
* **던더 접근 금지:** `__`로 시작하는 속성 및 식별자(`__globals__`, `__subclasses__`, `__builtins__` 등) 접근 금지

---

## 6. DI 컨테이너, 프로토콜, 코딩 규약

* **하이브리드 DI (`AppContainer`):**
  * 저장소와 서비스는 `@repository`, `@service` 클래스로 작성하고 생성자 타입 힌트로 의존성을 주입받습니다.
  * `get_type_hints()`가 런타임에 읽을 수 있도록 생성자 주입 타입(`Settings`, `FastMCP`, `ToolRepository` 등)은 `if TYPE_CHECKING:` 안이 아니라 **파일 최상단에서 직접 임포트**합니다.
  * `FastMCP`는 제네릭 매개변수 없이(`FastMCP`) 등록·주입 키를 맞춥니다.
  * MCP 프리미티브 핸들러(`@tool`/`@resource`/`@prompt`)는 클래스로 감싸지 않고 순수 `async def` 함수로 작성하며, 필요한 빈은 `Annotated[T, Depends(resolve_bean(T))]` 별칭으로 주입합니다.
* **`stdout` 오염 절대 금지:** `stdio` 전송에서 `stdout`은 JSON-RPC 전용 통로입니다. `print()` 사용을 금지하며 모든 로그는 `stderr`로 출력합니다.
* **미들웨어 계층 분리:**
  * `AccessControlMiddleware`(FastMCP `Middleware`)는 `mcp.add_middleware()`에 등록합니다. `PermissionError`는 마스킹되지 않도록 `McpError(code=INVALID_REQUEST, message=str(exc))`로 변환합니다.
  * HTTP `401` + `WWW-Authenticate` 디스커버리용 ASGI 미들웨어는 `mcp.add_middleware()`에 넣지 않고 `http_app(middleware=...)` 또는 `run(transport="http", ..., middleware=...)` 계층에서만 결합합니다.
  * `build_mcp_server()`는 `spec_map` 참조를 공유하기 위해 재할당(`=`) 대신 **`spec_map.update(...)`**를 사용합니다.
* **Python 3.12+ & Pyright 엄격 타입:** 내장 제네릭(`A | None`, `list[str]`, `dict[str, Any]`)과 `collections.abc`를 사용하고, `Unknown` 타입이 발생하지 않게 작성합니다. 블로킹 I/O 대신 비동기 API(`asyncio.sleep`, `httpx.AsyncClient`)를 사용합니다.
* **검증 명령:** 변경 후 `uv run pyright`와 `uv run pytest -vv` 통과를 확인합니다. 테스트 시에는 `tmp_path`로 DB·`sandbox`·`generated` 경로를 격리하고, 익명 HTTP 인메모리 테스트에서는 `server.core.context.get_http_request` 소켓 IP를 명시적으로 모킹합니다.

---

## 7. 생성 도구 코드 예시 (`stage_tool_draft` 제출용)

`stage_tool_draft`에 제출하는 `code`에는 `@tool(...)` 데코레이터를 직접 쓰지 않습니다(승격 시 서버가 `name`, `description`, `permissions`, `toolset="generated"`를 자동 부착).

```python
async def calc_discount(price: float, rate: float) -> float:
    """가격과 할인율을 받아 최종 결제 금액을 계산합니다.

    Args:
        price: 원래 가격 (0 이상).
        rate: 할인율 (0.0 ~ 1.0, 예: 20% 할인은 0.2).
    """
    if price < 0 or not (0.0 <= rate <= 1.0):
        raise ValueError("price는 0 이상, rate는 0.0~1.0 범위여야 합니다.")
    return round(price * (1.0 - rate), 2)
```

대응 `test_cases` 예시:
```json
[
  {"args": {"price": 10000, "rate": 0.2}, "expected": 8000.0},
  {"args": {"price": 10000, "rate": 1.5}, "expect_error": true}
]
```