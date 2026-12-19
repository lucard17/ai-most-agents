"""Окно контекста процесса claude (максимум токенов) — верхняя граница графика контекста.

Порядок, как у Claude Code: env из `--settings` команды процесса (его Claude Code ставит поверх окружения
процесса) → CLAUDE_CODE_MAX_CONTEXT_TOKENS процесса → суффикс `[1m]` в модели запуска → AIA_CONTEXT_WINDOW процесса → 1 000 000.
Читаем только эти ключи из /proc/<pid>/environ и cmdline; остальное окружение не трогаем и никуда не отдаём.
"""
import json, os, re

DEFAULT = 1_000_000
_KEYS = (b"CLAUDE_CODE_MAX_CONTEXT_TOKENS", b"AIA_CONTEXT_WINDOW", b"ANTHROPIC_MODEL")


def _argv(pid, proc):
    try:
        with open(f"{proc}/{pid}/cmdline", "rb") as f:
            return [a for a in f.read().decode("utf-8", "replace").split("\0") if a]
    except OSError:
        return []


def _settings_env(argv):
    """env из всех `--settings` команды процесса (JSON-строка или файл): поздний перекрывает ранний, как в Claude Code."""
    out = {}
    for i, a in enumerate(argv):
        if a == "--settings" and i + 1 < len(argv):
            raw = argv[i + 1]
        elif a.startswith("--settings="):
            raw = a.split("=", 1)[1]
        else:
            continue
        try:
            d = json.loads(raw)
        except ValueError:
            try:
                with open(raw, encoding="utf-8") as f:
                    d = json.load(f)
            except (OSError, ValueError):
                continue
        env = d.get("env") if isinstance(d, dict) else None
        if isinstance(env, dict):
            out.update(env)
    return out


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
    """→ {"tokens": N, "source": "settings|environ|model-1m|aia-env|default"}."""
    if not pid:
        return {"tokens": DEFAULT, "source": "default"}
    argv = _argv(pid, proc)
    n = _num(str(_settings_env(argv).get("CLAUDE_CODE_MAX_CONTEXT_TOKENS") or ""))
    if n:
        return {"tokens": n, "source": "settings"}
    env = _env(pid, proc)
    n = _num(env.get("CLAUDE_CODE_MAX_CONTEXT_TOKENS"))
    if n:
        return {"tokens": n, "source": "environ"}
    if "[1m]" in "\0".join(argv) or "[1m]" in env.get("ANTHROPIC_MODEL", ""):
        return {"tokens": 1_000_000, "source": "model-1m"}
    n = _num(env.get("AIA_CONTEXT_WINDOW"))
    if n:
        return {"tokens": n, "source": "aia-env"}
    return {"tokens": DEFAULT, "source": "default"}
