"""
[도구 탐색용 로컬 DB Registry] SQLite FTS5 기반 도구 레지스트리
"""

import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Literal, cast

from sqlalchemy import JSON, DateTime, String, Text, func, select, text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from server.core.config import get_settings
from server.core.context import TenantContext
from server.core.decorator import PrimitiveSpec

ToolStatus = Literal["staged", "verified", "promoted", "deprecated"]
_FTS_TOKEN_RE = re.compile(r"[0-9A-Za-z가-힣]+")


class ToolModel(DeclarativeBase):
    """DataBase Entity"""

    __tablename__ = "tools"

    name: Mapped[str] = mapped_column(String(128), primary_key=True)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    toolset: Mapped[str] = mapped_column(String(64), nullable=False, default="default")
    permissions: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    tenant_id: Mapped[str | None] = mapped_column(
        String(128), nullable=True, index=True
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
    tenant_id: str | None = None
    status: ToolStatus = "promoted"


class ToolRepository:
    """SQLAlchemy 2.0 + SQLite FTS5 하이브리드 저장소"""

    def __init__(self, db_path: Path) -> None:
        db_path.parent.mkdir(parents=True, exist_ok=True)
        self._engine: AsyncEngine = create_async_engine(
            f"sqlite+aiosqlite:///{db_path}", connect_args={"timeout": 5.0}
        )
        self._session_factory: async_sessionmaker[AsyncSession] = async_sessionmaker(
            self._engine, expire_on_commit=False
        )

    async def init_schema(self) -> None:
        """서버 기동(lifespan) 시 WAL 모드 활성화, ORM 테이블 및 FTS5 가상 테이블을 초기화합니다."""
        async with self._engine.begin() as conn:
            await conn.execute(text("PRAGMA journal_mode=WAL;"))
            await conn.run_sync(DeclarativeBase.metadata.create_all)
            await conn.execute(
                text(
                    "CREATE VIRTUAL TABLE IF NOT EXISTS tools_fts "
                    "USING fts5(name, description, toolset)"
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

        if not was_promoted and is_promoted:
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
        elif was_promoted and not is_promoted:
            await session.execute(
                text("DELETE FROM tools_fts WHERE name = :name"), {"name": model.name}
            )
        elif was_promoted and is_promoted and text_changed:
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
        """세션 내에서 변경된 필드가 있을 때만 ORM과 FTS5를 갱신합니다."""
        model = await session.get(ToolModel, record.name)
        next_perms = list(record.permissions)

        if model is None:
            model = ToolModel(
                name=record.name,
                description=record.description,
                toolset=record.toolset,
                permissions=next_perms,
                tenant_id=record.tenant_id,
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
            or model.tenant_id != record.tenant_id
            or model.module_path != record.module_path
            or model.status != record.status
        )
        if not text_changed and not meta_changed:
            return

        was_promoted = model.status == "promoted"
        model.description = record.description
        model.toolset = record.toolset
        model.permissions = next_perms
        model.tenant_id = record.tenant_id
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
    ) -> None:
        """상태 전이와 FTS5 동기화의 단일 진실 공급원(Single Source of Truth)"""
        next_path = module_path if module_path is not None else model.module_path
        if model.status == status and model.module_path == next_path:
            return

        was_promoted = model.status == "promoted"
        model.status = status
        model.module_path = next_path

        await self._sync_fts_diff(
            session, model, was_promoted=was_promoted, text_changed=False
        )

    async def upsert_record(self, record: ToolRecord) -> None:
        async with self._session_factory() as session, session.begin():
            await self._upsert_in_session(session, record)

    async def update_status(
        self, name: str, status: ToolStatus, module_path: str | None = None
    ) -> None:
        """승격 및 도구 status 변경"""
        async with self._session_factory() as session, session.begin():
            model = await session.get(ToolModel, name)
            if model is None:
                raise KeyError(f"등록되지 않은 도구입니다: '{name}'")

            await self._apply_status(session, model, status, module_path)

    async def sync_from_specs(self, spec_map: dict[str, PrimitiveSpec]) -> None:
        """단일 트랜잭션으로 활성 도구를 동기화하고, 삭제된 도구는 _apply_status로 비활성화합니다."""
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
                        tenant_id=spec.tenant_id,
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
        async with self._session_factory() as session, session.begin():
            model = await session.get(ToolModel, name)
            if model is not None:
                await session.delete(model)
            await session.execute(
                text("DELETE FROM tools_fts WHERE name = :name"), {"name": name}
            )

    @staticmethod
    def _build_fts_query(raw_quary: str) -> str:
        tokens = _FTS_TOKEN_RE.findall(raw_quary)
        return " OR ".join(f'"{tok}"' for tok in tokens) if tokens else ""

    async def search_accessible(
        self, query: str, tenant: TenantContext, limit: int = 5
    ) -> list[ToolRecord]:
        """BM25 검색 후 테넌트 소유권 및 RBAC 권한을 통과한 도구만 반환합니다."""
        fts_quary = self._build_fts_query(query)
        if not fts_quary:
            return []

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
                ToolModel.name.in_(ranked_names),
                ToolModel.status == "promoted",
                ToolModel.tenant_id.is_(None)
                | (ToolModel.tenant_id == tenant.tenant_id),
            )

            models_by_name = {m.name: m for m in (await session.scalars(stmt)).all()}

        # BM25 순위 보전 + RBAC 권한 검증
        matched: list[ToolRecord] = []
        for name in ranked_names:
            model = models_by_name.get(name)
            if model is None:
                continue
            perms = tuple(model.permissions)
            if not tenant.has_permissions(perms):
                continue

            matched.append(
                ToolRecord(
                    name=model.name,
                    description=model.description,
                    toolset=model.toolset,
                    permissions=perms,
                    tenant_id=model.tenant_id,
                    module_path=model.module_path,
                    status=cast(ToolStatus, model.status),
                )
            )

            if len(matched) >= limit:
                break

        return matched


# 전역 저장소 인스턴스 (경로는 core/config.py 설정과 연결)
tool_repository: ToolRepository = ToolRepository(get_settings().tool_db_path)
