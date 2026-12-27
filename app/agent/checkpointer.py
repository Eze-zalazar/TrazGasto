from contextlib import AbstractContextManager
import os

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.postgres import PostgresSaver

_checkpointer = None
_checkpointer_cm: AbstractContextManager | None = None


def get_default_checkpointer():
    """Return a lazily initialized checkpointer (PostgresSaver if configured, else InMemorySaver)."""
    global _checkpointer, _checkpointer_cm
    if _checkpointer is None:
        db_url = os.environ.get("CHECKPOINTER_DATABASE_URL")
        if db_url:
            cm = PostgresSaver.from_conn_string(db_url)
            saver = cm.__enter__()
            saver.setup()
            _checkpointer_cm = cm
            _checkpointer = saver
        else:
            _checkpointer = InMemorySaver()
    return _checkpointer


def close_checkpointer() -> None:
    """Close the active PostgresSaver context manager if open."""
    global _checkpointer, _checkpointer_cm
    if _checkpointer_cm is not None:
        _checkpointer_cm.__exit__(None, None, None)
        _checkpointer_cm = None
    _checkpointer = None
