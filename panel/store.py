"""Хранилище панели: SQLite ~/.local/state/agents-web/panel.db (реестр агентов, группы, раскладки, журнал действий). Расход токенов и пробуждения агентов
панель не считает сама: их ведёт `aia dashboard` (ai-most-agents), панель берёт готовое через /api/role."""
import os, sqlite3

DB = os.path.expanduser("~/.local/state/agents-web/panel.db")


def connect(path=DB):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    return sqlite3.connect(path, timeout=10, check_same_thread=False)
