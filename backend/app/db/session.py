"""SQLAlchemy 2 engine and session helpers."""

from functools import lru_cache

from sqlalchemy import Engine, create_engine, text

from app.core.config import get_settings


@lru_cache
def get_engine() -> Engine:
    """Lazily create the SQLAlchemy engine from DATABASE_URL."""
    url = get_settings().normalized_database_url
    if not url:
        raise RuntimeError("DATABASE_URL is not configured")
    return create_engine(
        url,
        pool_pre_ping=True,
        pool_size=5,
        max_overflow=5,
    )


def check_db_connection() -> bool:
    """Run a lightweight SELECT 1 against Postgres."""
    engine = get_engine()
    with engine.connect() as conn:
        result = conn.execute(text("SELECT 1"))
        return result.scalar() == 1
