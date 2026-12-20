"""Limits of the subscriptions for the panel — the same layer as `aia limits`: `aia.limits.collect` with its cache file
(limits.max_age), so the panel and the CLI do not poll the sources twice. An unexpected failure of the layer is its type
name and an empty list, never an exception and never a key."""
import os, sys, time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.realpath(__file__)), "..", "..", "src"))


def alert_after():
    """Порог серии ошибок одного источника (`limits.alert_after` конфига aia, по умолчанию 3)."""
    try:
        from aia import config, limits
        return limits.alert_after(config.load())
    except Exception:
        return 3


def data(collect=None, cfg=None, now=None):
    """{"at": unix, "subscriptions": rows} of the configured subscriptions; `collect` (tests) replaces the layer call."""
    now = time.time() if now is None else now
    try:
        if collect is None:
            from aia import config, limits
            cfg = config.load() if cfg is None else cfg
            rows = limits.collect(cfg, now=now)
        else:
            rows = collect(cfg)
    except Exception as e:
        return {"at": int(now), "error": type(e).__name__, "subscriptions": []}
    return {"at": int(now), "subscriptions": rows if isinstance(rows, list) else []}
