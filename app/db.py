"""引擎与会话管理。

写路径统一走 run_write：一个 session 内完成「更新标签 + 插入历史」，最后只 commit
一次，保证两条写入同事务；SQLite 下遇到写锁冲突按退避重试，重试后由版本 CAS
判定冲突，不会丢版本。
"""
from __future__ import annotations

import time
from typing import Callable, TypeVar

import sqlalchemy as sa
from sqlalchemy import Engine
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

T = TypeVar("T")

SQLITE_LOCK_RETRIES = 4
SQLITE_LOCK_BACKOFF_SECONDS = 0.05


def create_engine_from_url(url: str, *, echo: bool = False) -> Engine:
    """按 URL 建引擎；SQLite 打开外键约束、WAL 与忙等，PostgreSQL 用连接池。"""
    kwargs: dict[str, object] = {"echo": echo, "pool_pre_ping": True, "future": True}
    if url.startswith("sqlite"):
        kwargs["connect_args"] = {"check_same_thread": False, "timeout": 20}
    else:
        kwargs["pool_size"] = 5
        kwargs["max_overflow"] = 10
    engine = sa.create_engine(url, **kwargs)

    if url.startswith("sqlite"):

        @sa.event.listens_for(engine, "connect")
        def _set_sqlite_pragmas(dbapi_connection, _record):  # type: ignore[no-untyped-def]
            cursor = dbapi_connection.cursor()
            try:
                cursor.execute("PRAGMA foreign_keys=ON")
                cursor.execute("PRAGMA busy_timeout=20000")
                cursor.execute("PRAGMA journal_mode=WAL")
            finally:
                cursor.close()

    return engine


def _is_sqlite_locked(exc: OperationalError) -> bool:
    message = str(getattr(exc, "orig", exc)).lower()
    return "database is locked" in message or "database table is locked" in message


def run_read(engine: Engine, work: Callable[[Session], T]) -> T:
    """只读事务：不 commit，读完即关。"""
    with Session(engine) as session:
        return work(session)


def run_write(engine: Engine, work: Callable[[Session], T], *, attempts: int = SQLITE_LOCK_RETRIES) -> T:
    """写事务：work 内完成全部写入，成功后统一 commit，异常统一 rollback。"""
    last_error: Exception | None = None
    for attempt in range(attempts):
        session = Session(engine, expire_on_commit=False)
        try:
            value = work(session)
            session.commit()
            return value
        except OperationalError as exc:  # SQLite 并发写锁：退避后重跑 work
            session.rollback()
            last_error = exc
            if engine.dialect.name != "sqlite" or not _is_sqlite_locked(exc) or attempt == attempts - 1:
                raise
            time.sleep(SQLITE_LOCK_BACKOFF_SECONDS * (attempt + 1))
        except BaseException:
            session.rollback()
            raise
        finally:
            session.close()
    assert last_error is not None
    raise last_error
