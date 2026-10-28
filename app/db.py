"""Async SQLAlchemy access to the PC12 PostgreSQL `business` schema."""

from collections.abc import AsyncIterator

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.config import settings

engine = create_async_engine(
    settings.sqlalchemy_url,
    pool_pre_ping=True,
    connect_args={
        # `business` first so unqualified names resolve there; `public` second for the
        # read-only tc_* views Traccar owns. ssl=False matches the verified Phase A/B
        # path: the server refuses an SSL upgrade.
        "server_settings": {"search_path": "business, public"},
        "ssl": False,
    },
)

SessionLocal = async_sessionmaker(engine, expire_on_commit=False)

HEALTH_QUERY = text("SELECT 1 FROM business.driver LIMIT 0")


async def get_db() -> AsyncIterator[AsyncSession]:
    async with SessionLocal() as session:
        yield session


async def test_connection() -> None:
    """Raise if the role, the database, or the business schema is unreachable."""
    async with engine.connect() as conn:
        await conn.execute(HEALTH_QUERY)
