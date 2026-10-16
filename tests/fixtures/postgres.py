"""Opt-in PostgreSQL integration fixtures; every corpus has a fresh namespace."""
import os
from genshin_assistant.ai.rag.postgres import default_settings_path

POSTGRES_CONFIGURED=bool(os.environ.get('GENSHIN_RAG_POSTGRES_DSN') or default_settings_path().is_file())
