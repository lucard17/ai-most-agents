"""Окно контекста процесса claude (максимум токенов) — верхняя граница графика контекста (l17 14.12: «максимальный предел отдельной линией, он зависит от модели»).

Порядок, как в aia (openspec session-window): CLAUDE_CODE_MAX_CONTEXT_TOKENS процесса → суффикс `[1m]` в модели запуска → AIA_CONTEXT_WINDOW процесса → 1 000 000.
Читаем только эти ключи из /proc/<pid>/environ и cmdline; остальное окружение не трогаем и никуда не отдаём.
"""
import os, re

DEFAULT = 1_000_000
_KEYS = (b"CLAUDE_CODE_MAX_CONTEXT_TOKENS", b"AIA_CONTEXT_WINDOW", b"ANTHROPIC_MODEL")


def _env(pid, proc):
    out = {}
    try:
        with open(f"{proc}/{pid}/environ", "rb") as f:
            for kv in f.read().split(b"\0"):
                k, _, v = kv.partition(b"=")
                if k in _KEYS:
                    out[k.decode()] = v.decode("utf-8", "replace")
    except OSError:
        pass
    return out


def _num(s):
    s = (s or "").strip()
    return int(s) if re.fullmatch(r"[0-9]{4,9}", s) else None


def context_window(pid, proc="/proc"):
    """→ {"tokens": N, "source": "environ|model-1m|aia-env|default"}."""
    if not pid:
        return {"tokens": DEFAULT, "source": "default"}
    env = _env(pid, proc)
    n = _num(env.get("CLAUDE_CODE_MAX_CONTEXT_TOKENS"))
    if n:
        return {"tokens": n, "source": "environ"}
    try:
        with open(f"{proc}/{pid}/cmdline", "rb") as f:
            argv = f.read().decode("utf-8", "replace")
    except OSError:
        argv = ""
    if "[1m]" in argv or "[1m]" in env.get("ANTHROPIC_MODEL", ""):
        return {"tokens": 1_000_000, "source": "model-1m"}
    n = _num(env.get("AIA_CONTEXT_WINDOW"))
    if n:
        return {"tokens": n, "source": "aia-env"}
    return {"tokens": DEFAULT, "source": "default"}
