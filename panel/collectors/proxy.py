"""Прокси-failover для панели: то же, что `aia proxy status --json` — `aia.proxy_failover.fetch_status` по адресу
`proxy_failover.listen` из конфига aia. Не запущен — `running: false` (и `enabled`/`listen` из конфига). Ключей в ответе
нет: состояния аккаунтов (closed/open/half), ключ fallback найден/нет, сегодняшние $ против потолка, paused."""
import time

from . import _engine  # noqa: F401  (src on sys.path, once)


def data(cfg=None, fetch=None, now=None):
    """`{"at", "running", "enabled", "listen", …статус прокси}`; `fetch` (тесты) заменяет запрос к прокси."""
    now = time.time() if now is None else now
    try:
        from aia import config, proxy_failover
        cfg = config.load() if cfg is None else cfg
        s = proxy_failover.settings(cfg)
    except Exception as e:
        return {"at": int(now), "running": False, "error": type(e).__name__}
    listen = s.get("listen") or "127.0.0.1:8788"
    try:
        st = (fetch or proxy_failover.fetch_status)(listen)
    except Exception:
        st = None
    out = {"at": int(now), "running": isinstance(st, dict), "enabled": bool(s.get("enabled")), "listen": listen}
    if isinstance(st, dict):
        out.update(st)
        out.update({"at": int(now), "running": True})
    return out
