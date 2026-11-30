import os
from collections.abc import Generator

from dotenv import load_dotenv
from sqlalchemy import create_engine, make_url
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

load_dotenv()

# SQLite for local development and tests, PostgreSQL in Docker:
#   sqlite:///./users.db
#   postgresql+psycopg://user:password@db:5432/user_management
DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./users.db")
IS_SQLITE = make_url(DATABASE_URL).get_backend_name() == "sqlite"

# check_same_thread is a SQLite-only option (FastAPI uses a session from more
# than one thread); the PostgreSQL driver rejects unknown options, so it is
# only passed to SQLite.
connect_args = {"check_same_thread": False} if IS_SQLITE else {}

# pool_pre_ping: test a pooled connection before using it, so a database
# restart (e.g. `docker compose restart db`) doesn't make the next request fail.
engine = create_engine(DATABASE_URL, connect_args=connect_args, pool_pre_ping=True)

SessionLocal = sessionmaker(bind=engine, autoflush=False)


class Base(DeclarativeBase):
    pass


def get_db() -> Generator[Session, None, None]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def get_session_factory() -> sessionmaker[Session]:
    """For work that runs AFTER the response (background tasks).

    The request's session from get_db is closed by then, so the task opens its
    own sessions from this factory. A dependency, so tests can override it.
    """
    return SessionLocal
