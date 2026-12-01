"""Integration tests run against a real PostgreSQL database whose name ends in `_test`.

The schema is built with the Alembic migrations, and tables are emptied between tests.
Set REQUIRE_DATABASE=1 to fail instead of skipping when the server is unreachable.
"""

import os
from collections.abc import Iterator
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine, make_url, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, sessionmaker

from app.api.deps import get_pipeline, get_storage
from app.core.config import Settings, get_settings
from app.core.database import session_factory_dependency
from app.main import create_app
from app.models import Base
from app.services.pipeline import DocumentPipeline
from app.services.storage import FileStorage

BACKEND_DIR = Path(__file__).resolve().parents[2]


def _test_database_url() -> str:
    configured = os.environ.get("TEST_DATABASE_URL")
    if configured:
        return configured
    url = make_url(get_settings().database_url).set(database="reconiq_test")
    return url.render_as_string(hide_password=False)


@pytest.fixture(scope="session")
def database_url() -> str:
    url = make_url(_test_database_url())
    if not (url.database or "").endswith("_test"):
        pytest.fail("Refusing to run: the test database name must end in '_test'.")

    admin = create_engine(
        url.set(database="postgres"),
        isolation_level="AUTOCOMMIT",
        connect_args={"connect_timeout": 3},
    )
    try:
        with admin.connect() as connection:
            exists = connection.scalar(
                text("SELECT 1 FROM pg_database WHERE datname = :name"), {"name": url.database}
            )
            if not exists:
                connection.execute(text(f'CREATE DATABASE "{url.database}"'))
    except OperationalError as error:
        message = f"PostgreSQL is not reachable: {error.orig}"
        if os.environ.get("REQUIRE_DATABASE"):
            pytest.fail(message)
        pytest.skip(message)
    finally:
        admin.dispose()
    return url.render_as_string(hide_password=False)


@pytest.fixture(scope="session")
def alembic_config(database_url: str) -> Config:
    config = Config(str(BACKEND_DIR / "alembic.ini"))
    config.set_main_option("sqlalchemy.url", database_url.replace("%", "%%"))
    return config


@pytest.fixture(scope="session")
def engine(database_url: str, alembic_config: Config) -> Iterator[Engine]:
    command.upgrade(alembic_config, "head")
    engine = create_engine(database_url, connect_args={"connect_timeout": 5})
    yield engine
    engine.dispose()


@pytest.fixture
def session_factory(engine: Engine) -> Iterator[sessionmaker[Session]]:
    tables = ", ".join(f'"{table.name}"' for table in Base.metadata.sorted_tables)
    with engine.begin() as connection:
        connection.execute(text(f"TRUNCATE {tables} CASCADE"))
    yield sessionmaker(bind=engine, expire_on_commit=False)


@pytest.fixture
def session(session_factory: sessionmaker[Session]) -> Iterator[Session]:
    with session_factory() as session:
        yield session


@pytest.fixture
def storage(tmp_path: Path) -> FileStorage:
    return FileStorage(tmp_path / "storage")


@pytest.fixture
def settings() -> Settings:
    return Settings(_env_file=None, max_upload_mb=1, max_pages_per_document=5)


@pytest.fixture
def pipeline(settings: Settings) -> DocumentPipeline:
    """Rules only: no OCR models and no language model."""
    return DocumentPipeline(settings, ocr=None, llm=None)


@pytest.fixture
def client(
    session_factory: sessionmaker[Session],
    storage: FileStorage,
    settings: Settings,
    pipeline: DocumentPipeline,
) -> Iterator[TestClient]:
    app = create_app()
    app.dependency_overrides.update(
        {
            session_factory_dependency: lambda: session_factory,
            get_settings: lambda: settings,
            get_storage: lambda: storage,
            get_pipeline: lambda: pipeline,
        }
    )
    with TestClient(app) as client:
        yield client
