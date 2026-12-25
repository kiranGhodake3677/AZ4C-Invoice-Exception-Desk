"""LangGraph invoice exception desk application."""

import os

# Set this before importing LangGraph's SQLite checkpoint serializer.
os.environ.setdefault("LANGGRAPH_STRICT_MSGPACK", "true")

__version__ = "1.0.0"
