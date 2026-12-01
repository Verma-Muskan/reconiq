"""SQLAlchemy engine and session management."""

from collections.abc import Iterator
from functools import lru_cache
from typing import Annotated

from fastapi import Depends
from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings


@lru_cache
def get_engine() -> Engine:
    return create_engine(
        get_settings().database_url,
        pool_pre_ping=True,
        connect_args={"connect_timeout": 5},
    )


@lru_cache
def get_session_factory() -> sessionmaker[Session]:
    return sessionmaker(bind=get_engine(), expire_on_commit=False)


def session_factory_dependency() -> sessionmaker[Session]:
    """Overridden in tests; background work uses it to open its own sessions."""
    return get_session_factory()


def get_session(
    factory: Annotated[sessionmaker[Session], Depends(session_factory_dependency)],
) -> Iterator[Session]:
    """FastAPI dependency. Services decide when to commit."""
    with factory() as session:
        yield session
