"""
[도구 탐색용 로컬 DB Registry] SQLite FTS5 기반 도구 레지스트리
"""

import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Final, Literal, cast

from sqlalchemy import JSON, DateTime, String, Text, func, select, text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from server.core.config import Settings
from server.core.container import repository
from server.core.context import AccessContext
from server.core.decorator import PrimitiveSpec

ToolStatus = Literal["staged", "verified", "promoted", "deprecated"]

# 상단 정규식: '_'를 토큰에서 제외해 개별 단어로 분리 + snake_case 구문 부스팅용 패턴 추가
_FTS_TOKEN_RE = re.compile(r"[0-9A-Za-z가-힣]+")
_SNAKE_CHUNK_RE: Final[re.Pattern[str]] = re.compile(
    r"[0-9A-Za-z가-힣]+(?:_[0-9A-Za-z가-힣]+)+"
)
_UNSET: Final[object] = object()


# 반드시 DeclarativeBase를 상속한 중간 Base 클래스를 먼저 정의
class Base(DeclarativeBase):
    pass


class ToolModel(Base):
    """DataBase Entity"""

    __tablename__ = "tools"

    name: Mapped[str] = mapped_column(String(128), primary_key=True)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    toolset: Mapped[str] = mapped_column(String(64), nullable=False, default="default")
    permissions: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    # None=글로벌 공용, "<client_id>"=클라이언트/익명IP 전용, "<client_id>:<tenant_id>"=테넌트 전용
    owner_scope: Mapped[str | None] = mapped_column(
        String(255), nullable=True, index=True
    )
    module_path: Mapped[str] = mapped_column(String(255), nullable=False)
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="promoted", index=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(), onupdate=func.now()
    )


@dataclass(frozen=True)
class ToolRecord:
    name: str
    description: str
    toolset: str
    permissions: tuple[str, ...]
    module_path: str
    owner_scope: str | None
    status: ToolStatus = "promoted"

    @classmethod
    def from_model(cls, model: ToolModel) -> "ToolRecord":
        return cls(
            name=model.name,
            description=model.description,
            toolset=model.toolset,
            permissions=tuple(model.permissions),
            owner_scope=model.owner_scope,
            module_path=model.module_path,
            status=cast(ToolStatus, model.status),
        )


@repository
class ToolRepository:
    """SQLAlchemy 2.0 Async + SQLite FTS5 기반 3계층 스코프 도구 레지스트리"""

    def __init__(self, settings: Settings) -> None:
        db_path: Path = settings.tool_db_path
        if str(db_path) == ":memory:":
            db_url = "sqlite+aiosqlite:///:memory:"
        else:
            db_path.parent.mkdir(parents=True, exist_ok=True)
            db_url = f"sqlite+aiosqlite:///{db_path.resolve().as_posix()}"

        self._engine: AsyncEngine = create_async_engine(
            db_url, connect_args={"timeout": 5.0}
        )
        self._session_factory: async_sessionmaker[AsyncSession] = async_sessionmaker(
            self._engine, expire_on_commit=False
        )

    async def startup(self) -> None:
        await self.init_schema()

    async def shutdown(self) -> None:
        await self.dispose()

    async def init_schema(self) -> None:
        """서버 기동(lifespan) 시 WAL 모드 활성화, ORM 테이블 및 FTS5 가상 테이블을 초기화합니다."""
        async with self._engine.begin() as conn:
            await conn.execute(text("PRAGMA journal_mode=WAL;"))
            await conn.run_sync(Base.metadata.create_all)
            await conn.execute(
                text(
                    "CREATE VIRTUAL TABLE IF NOT EXISTS tools_fts "
                    "USING fts5("
                    "name, description, toolset, "
                    "tokenize=\"unicode61 separators '_'\""
                    ")"
                )
            )

    async def dispose(self) -> None:
        """서버 종료(lifespan) 시 커넥션 풀과 백그라운드 스레드를 정리합니다."""
        await self._engine.dispose()

    @staticmethod
    async def _sync_fts_diff(
        session: AsyncSession,
        model: ToolModel,
        *,
        was_promoted: bool,
        text_changed: bool,
    ) -> None:
        """이전 상태와 변경 여부를 비교해 필요한 FTS5 쿼리만 최소 실행합니다."""
        is_promoted = model.status == "promoted"

        if not was_promoted and is_promoted:  # promoted 승격
            await session.execute(
                text(
                    "INSERT INTO tools_fts(name, description, toolset) "
                    "VALUES (:name, :description, :toolset)"
                ),
                {
                    "name": model.name,
                    "description": model.description,
                    "toolset": model.toolset,
                },
            )
        elif was_promoted and not is_promoted:  # promoted 해제
            await session.execute(
                text("DELETE FROM tools_fts WHERE name = :name"), {"name": model.name}
            )
        elif (
            was_promoted and is_promoted and text_changed
        ):  # promoted인 상태에서 context 변경
            await session.execute(
                text(
                    "UPDATE tools_fts "
                    "SET description = :description, toolset = :toolset "
                    "WHERE name = :name"
                ),
                {
                    "name": model.name,
                    "description": model.description,
                    "toolset": model.toolset,
                },
            )

    async def _upsert_in_session(
        self, session: AsyncSession, record: ToolRecord
    ) -> None:
        """열린 트랜잭션 내에서 변경된 필드가 있을 때만 ORM과 FTS5를 갱신"""
        model = await session.get(ToolModel, record.name)
        next_perms = list(record.permissions)

        if model is None:
            model = ToolModel(
                name=record.name,
                description=record.description,
                toolset=record.toolset,
                permissions=next_perms,
                owner_scope=record.owner_scope,
                module_path=record.module_path,
                status=record.status,
            )
            session.add(model)
            await self._sync_fts_diff(
                session, model, was_promoted=False, text_changed=True
            )
            return

        text_changed = (
            model.description != record.description or model.toolset != record.toolset
        )
        meta_changed = (
            model.permissions != next_perms
            or model.owner_scope != record.owner_scope
            or model.module_path != record.module_path
            or model.status != record.status
        )
        if not text_changed and not meta_changed:
            return

        was_promoted = model.status == "promoted"
        model.description = record.description
        model.toolset = record.toolset
        model.permissions = next_perms
        model.owner_scope = record.owner_scope
        model.module_path = record.module_path
        model.status = record.status

        await self._sync_fts_diff(
            session, model, was_promoted=was_promoted, text_changed=text_changed
        )

    async def _apply_status(
        self,
        session: AsyncSession,
        model: ToolModel,
        status: ToolStatus,
        module_path: str | None = None,
        owner_scope: str | None | object = _UNSET,
    ) -> None:
        """상태 전이와 FTS5 동기화의 단일 진실 공급원(Single Source of Truth)"""
        next_path = module_path if module_path is not None else model.module_path
        next_scope = (
            model.owner_scope
            if owner_scope is _UNSET
            else cast(str | None, owner_scope)
        )

        if (
            model.status == status
            and model.module_path == next_path
            and model.owner_scope == next_scope
        ):
            return

        was_promoted = model.status == "promoted"
        model.status = status
        model.module_path = next_path
        model.owner_scope = next_scope

        await self._sync_fts_diff(
            session, model, was_promoted=was_promoted, text_changed=False
        )

    async def get_record(self, name: str) -> ToolRecord | None:
        """도구 이름으로 단건 레코드 조회 (검증·승격 파이프라인에서 소유권·상태 확인용)"""
        async with self._session_factory() as session:
            model = await session.get(ToolModel, name)
            return ToolRecord.from_model(model) if model is not None else None

    async def upsert_record(self, record: ToolRecord) -> None:
        """단일 도구를 트랜잭션으로 등록 또는 갱신"""
        async with self._session_factory() as session, session.begin():
            await self._upsert_in_session(session, record)

    async def update_status(
        self,
        name: str,
        status: ToolStatus,
        module_path: str | None = None,
        owner_scope: str | None | object = _UNSET,
    ) -> None:
        """도구 상태 전이(staged -> verified -> promoted -> deprecated) 및 FTS5 동기화"""
        async with self._session_factory() as session, session.begin():
            model = await session.get(ToolModel, name)
            if model is None:
                raise KeyError(f"등록되지 않은 도구입니다: '{name}'")

            await self._apply_status(
                session, model, status, module_path, owner_scope=owner_scope
            )

    async def sync_from_specs(self, spec_map: dict[str, PrimitiveSpec]) -> None:
        """서버 기동 시 스캔된 spec_map과 DB 인덱스를 단일 트랜잭션으로 동기화"""
        active_names: set[str] = set()

        async with self._session_factory() as session, session.begin():
            for spec in spec_map.values():
                if spec.kind != "tool" or not spec.name:
                    continue
                active_names.add(spec.name)
                await self._upsert_in_session(
                    session,
                    ToolRecord(
                        name=spec.name,
                        description=spec.description or "",
                        toolset=spec.toolset,
                        permissions=spec.permissions,
                        owner_scope=spec.owner_scope,
                        module_path=spec.module_path,
                        status="promoted",
                    ),
                )

            stmt = select(ToolModel).where(ToolModel.status == "promoted")
            existing_promoted = list((await session.scalars(stmt)).all())
            for model in existing_promoted:
                if model.name not in active_names:
                    await self._apply_status(session, model, "deprecated")

    async def delete_record(self, name: str) -> None:
        """도구 레코드와 FTS5 인덱스를 원자적으로 삭제"""
        async with self._session_factory() as session, session.begin():
            model = await session.get(ToolModel, name)
            if model is not None:
                await session.delete(model)
            await session.execute(
                text("DELETE FROM tools_fts WHERE name = :name"), {"name": name}
            )

    async def rebuild_index(self) -> int:
        """승격된 전체 도구를 기준으로 FTS5 인덱스를 처음부터 재구축"""
        async with self._session_factory() as session, session.begin():
            await session.execute(text("DELETE FROM tools_fts"))
            stmt = select(ToolModel).where(ToolModel.status == "promoted")
            promoted = list((await session.scalars(stmt)).all())
            for model in promoted:
                await session.execute(
                    text(
                        "INSERT INTO tools_fts(name, description, toolset) "
                        "VALUES (:name, :description, :toolset)"
                    ),
                    {
                        "name": model.name,
                        "description": model.description,
                        "toolset": model.toolset,
                    },
                )

            return len(promoted)

    @staticmethod
    def _build_fts_query(raw_query: str) -> str:
        tokens = list(dict.fromkeys(_FTS_TOKEN_RE.findall(raw_query)))

        if not tokens:
            return ""

        terms: list[str] = [f'"{tok}"*' for tok in tokens]

        # snake_case 검색어 입력 시, 이니접 단어 구문을 함께 넣어 BM25 순위 우선 보장
        for chunk in dict.fromkeys(_SNAKE_CHUNK_RE.findall(raw_query)):
            parts = [p for p in chunk.split("_") if p]
            if len(parts) >= 2:
                terms.insert(0, f'"{" ".join(parts)}"')

        return " OR ".join(dict.fromkeys(terms))

    async def search_accessible(
        self, query: str, access_ctx: AccessContext, limit: int = 5
    ) -> list[ToolRecord]:
        """BM25 검색 후 소유 스코프(3계층), 활성 툴셋, 행위 권한을 모두 통과한 도구만 반환"""
        fts_quary = self._build_fts_query(query)
        if not fts_quary:
            return []

        # SQL의 IN 연산자는 NULL을 매칭하지 못하므로 is_(None)과 in_(non_null)을 명시적으로 결합
        non_null_scopes = [s for s in access_ctx.visible_scopes if s is not None]
        if non_null_scopes:
            scope_clause = ToolModel.owner_scope.is_(None) | ToolModel.owner_scope.in_(
                non_null_scopes
            )
        else:
            scope_clause = ToolModel.owner_scope.is_(None)

        conditions: list[Any] = [ToolModel.status == "promoted", scope_clause]

        if access_ctx.active_toolsets is not None:
            allowed_toolsets = access_ctx.active_toolsets | {"default", "terrarium"}
            conditions.append(ToolModel.toolset.in_(allowed_toolsets))

        async with self._session_factory() as session:
            # FTS5 에서 BM25 랭킹 순 후보 도구 조회
            rank_result = await session.execute(
                text(
                    "SELECT name FROM tools_fts WHERE tools_fts MATCH :q "
                    "ORDER BY bm25(tools_fts) LIMIT :lim"
                ),
                {"q": fts_quary, "lim": limit * 3},
            )

            ranked_names = [str(n) for n in rank_result.scalars().all()]
            if not ranked_names:
                return []

            # 상태 및 테넌트 격리 조건 필터링
            stmt = select(ToolModel).where(
                ToolModel.name.in_(ranked_names), *conditions
            )

            models_by_name = {m.name: m for m in (await session.scalars(stmt)).all()}

        # BM25 순위 보전 + RBAC 권한 검증
        matched: list[ToolRecord] = []
        for name in ranked_names:
            model = models_by_name.get(name)
            if model is None:
                continue

            record = ToolRecord.from_model(model)
            if not access_ctx.has_permissions(record.permissions):
                continue

            matched.append(record)

            if len(matched) >= limit:
                break

        return matched


# 전역 저장소 인스턴스 (경로는 core/config.py 설정과 연결)
# tool_repository: ToolRepository = ToolRepository(get_settings().tool_db_path)
