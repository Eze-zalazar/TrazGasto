import os

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.postgres import PostgresSaver
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

_checkpointer = None
_pool: ConnectionPool | None = None


def get_default_checkpointer():
    """Return a lazily initialized checkpointer (PostgresSaver if configured, else InMemorySaver)."""
    global _checkpointer, _pool
    if _checkpointer is None:
        db_url = os.environ.get("CHECKPOINTER_DATABASE_URL")
        if db_url:
            pool = ConnectionPool(conninfo=db_url, kwargs={"row_factory": dict_row})
            try:
                saver = PostgresSaver(pool)
                saver.setup()
            except Exception:
                pool.close()
                raise
            _pool = pool
            _checkpointer = saver
        else:
            _checkpointer = InMemorySaver()
    return _checkpointer


def close_checkpointer() -> None:
    """Close the active PostgreSQL connection pool if open."""
    global _checkpointer, _pool
    if _pool is not None:
        _pool.close()
        _pool = None
    _checkpointer = None
