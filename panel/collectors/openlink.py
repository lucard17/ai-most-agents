"""Открытие ссылки, по которой кликнули в панели (терминал, markdown-документ, лента ящика).

`POST /api/open` `{"url": "…"}` → `{"ok": true}` или `{"ok": false, "error": "…"}` (400).
URL открывает команда из конфига `link.open` (список argv, URL дописывается последним; по умолчанию `["xdg-open"]` —
системный обработчик https, то есть у l17 `browser-router` со своими правилами домен → браузер). Шелла нет: argv
списком, URL — отдельным аргументом. Только http/https с хостом, без пробелов и управляющих символов, не длиннее MAX.
Процесс не ждём: он отвязывается (start_new_session) и его вывод не идёт в лог панели.
"""
import json, os, subprocess
from urllib.parse import urlsplit

MAX = 4096
SPAWN = subprocess.Popen


def config_path():
    home = os.environ.get("AIA_CONFIG_HOME") or os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"), "ai-most-agents")
    return os.path.join(home, "config.json")


def command():
    """The opener argv: config `link.open` when it is a non-empty list of strings, else the default `["xdg-open"]`."""
    try:
        with open(config_path(), encoding="utf-8") as f:
            raw = (json.load(f) or {}).get("link", {}).get("open")
    except (OSError, ValueError, AttributeError):
        raw = None
    if isinstance(raw, list) and raw and all(isinstance(a, str) and a and "\0" not in a for a in raw):
        return list(raw)
    return ["xdg-open"]


def check(url):
    """Error text for a URL that may not be opened through the panel, None when it may."""
    if not isinstance(url, str) or not url:
        return "нужен url"
    if len(url) > MAX:
        return "слишком длинный url"
    if any(ch.isspace() or ord(ch) < 32 for ch in url):
        return "в url пробел или управляющий символ"
    try:
        u = urlsplit(url)
    except ValueError:
        return "неверный url"
    if u.scheme not in ("http", "https"):
        return "открываются только http/https-ссылки"
    if not u.netloc:
        return "в url нет хоста"
    return None


def open_url(url):
    err = check(url)
    if err:
        return {"ok": False, "error": err}
    try:
        SPAWN(command() + [url], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    except (OSError, ValueError) as e:
        return {"ok": False, "error": "команда открытия не запустилась: %s" % type(e).__name__}
    return {"ok": True}
