"""Database engine, declarative base, and session utilities for PostgreSQL and SQLite."""
import logging
from typing import Generator

from sqlalchemy import create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.orm import declarative_base, sessionmaker, Session
from sqlalchemy.pool import StaticPool

logger = logging.getLogger(__name__)

Base = declarative_base()

_engine_cache: dict[str, Engine] = {}
_session_factory_cache: dict[str, sessionmaker] = {}


def get_engine(database_url: str) -> Engine:
    """Return a cached SQLAlchemy engine configured for PostgreSQL or SQLite."""
    if database_url in _engine_cache:
        return _engine_cache[database_url]

    # Normalize PostgreSQL URLs to use modern psycopg 3 driver
    clean_url = database_url
    if clean_url.startswith("postgres://"):
        clean_url = "postgresql+psycopg://" + clean_url[len("postgres://"):]
    elif clean_url.startswith("postgresql://") and not clean_url.startswith("postgresql+"):
        clean_url = "postgresql+psycopg://" + clean_url[len("postgresql://"):]

    if clean_url.startswith("sqlite"):
        # SQLite setup (in-memory for tests or local file)
        connect_args = {"check_same_thread": False}
        if ":memory:" in clean_url:
            engine = create_engine(clean_url, connect_args=connect_args, poolclass=StaticPool)
        else:
            engine = create_engine(clean_url, connect_args=connect_args)
    else:
        # PostgreSQL setup with connection pooling and liveness verification
        engine = create_engine(
            clean_url,
            pool_pre_ping=True,
            pool_size=10,
            max_overflow=20,
            pool_recycle=1800,
        )

    _engine_cache[database_url] = engine
    return engine


def get_session_factory(engine: Engine) -> sessionmaker:
    """Return a sessionmaker bound to the given engine."""
    url_key = str(engine.url)
    if url_key not in _session_factory_cache:
        _session_factory_cache[url_key] = sessionmaker(
            bind=engine,
            autoflush=False,
            autocommit=False,
            expire_on_commit=False,
        )
    return _session_factory_cache[url_key]


def init_db(engine: Engine) -> None:
    """Idempotently create all relational tables defined in SQLAlchemy models and add missing columns."""
    from app.db import models  # noqa: F401
    Base.metadata.create_all(bind=engine)
    _ensure_columns(engine)
    logger.info("Initialized database schema on engine: %s", engine.url)


def _ensure_columns(engine: Engine) -> None:
    """Ensure any newly added columns in ORM models are added to existing SQLite or Postgres tables."""
    from sqlalchemy import inspect, text

    inspector = inspect(engine)
    table_names = inspector.get_table_names()

    for table_name, table in Base.metadata.tables.items():
        if table_name not in table_names:
            continue
        existing_cols = {col["name"].lower() for col in inspector.get_columns(table_name)}
        with engine.begin() as conn:
            for column in table.columns:
                if column.name.lower() not in existing_cols:
                    col_type = column.type.compile(engine.dialect)
                    nullable = "NULL" if column.nullable else "NOT NULL DEFAULT 1"
                    try:
                        conn.execute(text(f"ALTER TABLE {table_name} ADD COLUMN {column.name} {col_type} {nullable}"))
                        logger.info("Migrated schema: added column %s.%s (%s)", table_name, column.name, col_type)
                    except Exception as e:
                        logger.warning("Could not add column %s.%s: %s", table_name, column.name, e)


def get_db(database_url: str) -> Generator[Session, None, None]:
    """Provide a transactional database session scope."""
    engine = get_engine(database_url)
    factory = get_session_factory(engine)
    session: Session = factory()
    try:
        yield session
    finally:
        session.close()
