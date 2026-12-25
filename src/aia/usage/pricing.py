"""Weights of the token kinds and the price of a model (peak / off-peak money)."""

from __future__ import annotations

import datetime as dt

from .. import config
from .common import _pos


# what a token costs against the limit, relative to a plain input token
# ESTIMATES, not a bill: public ratios, with the cache-read weight the owner measured for the current model. Every one
# can be set in the config as usage.weights (keys below).
WEIGHTS = {"inp": 1.0, "out": 5.0, "cw1h": 2.0, "cw5m": 1.25, "cr": 0.05}


WEIGHT_KEYS = {"input": "inp", "output": "out", "cache_write_1h": "cw1h", "cache_write_5m": "cw5m", "cache_read": "cr"}


def window_days(cfg: dict | None = None) -> int:
    cfg = cfg if cfg is not None else config.load()
    try:
        return max(1, int(cfg.get("usage", {}).get("days") or 30))
    except (TypeError, ValueError):
        return 30


def weights(cfg: dict | None = None) -> dict:
    """The weights of the share: the defaults, with `usage.weights` of the config on top (a bad value is ignored)."""
    cfg = cfg if cfg is not None else config.load()
    given = cfg.get("usage", {}).get("weights")
    out = dict(WEIGHTS)
    for name, key in WEIGHT_KEYS.items():
        v = given.get(name) if isinstance(given, dict) else None
        if isinstance(v, (int, float)) and not isinstance(v, bool) and v >= 0 and v == v and v != float("inf"):
            out[key] = float(v)
    return out


class Pricing:
    """What a model costs, from the config (`usage.prices`, `usage.price_aliases`, `usage.peak_utc`): the price key of a
    model name (longest prefix wins, an alias maps a legacy name to the entry it is billed as), the limit-share weights that
    follow the price ratio, and the money of a bucket of tokens with the peak / off-peak rule. A model without a price has
    no key: no money for it, never zero."""

    def __init__(self, cfg: dict | None = None) -> None:
        cfg = cfg if cfg is not None else config.load()
        u = cfg.get("usage", {}) if isinstance(cfg.get("usage"), dict) else {}
        self.prices = {}
        for name, p in (u.get("prices") or {}).items():
            if isinstance(p, dict) and all(_pos(p.get(k)) for k in ("hit", "miss", "out")) and p["miss"] > 0:
                self.prices[str(name).lower()] = {k: float(p[k]) for k in ("hit", "miss", "out")}
        self.prefixes = {n: n for n in self.prices}
        for alias, target in (u.get("price_aliases") or {}).items():
            if isinstance(target, str) and target.lower() in self.prices:
                self.prefixes[str(alias).lower()] = target.lower()
        f = u.get("off_peak_factor", 0.5)
        self.factor = float(f) if _pos(f) else 0.5
        pk = u.get("peak_utc") if isinstance(u.get("peak_utc"), dict) else {}
        self.hours = [(int(a), int(b)) for a, b in (pk.get("hours") or []) if isinstance(a, int) and isinstance(b, int)]
        self.weekdays = {d for d in (pk.get("weekdays") or []) if isinstance(d, int)}
        self._keys: dict = {}

    def key(self, model) -> str:
        """The price key of a model name, '' when the model has no price."""
        if not isinstance(model, str) or not model:
            return ""
        got = self._keys.get(model)
        if got is None:
            m, got = model.lower(), ""
            for pre in sorted(self.prefixes, key=len, reverse=True):
                if m.startswith(pre):
                    got = self.prefixes[pre]
                    break
            self._keys[model] = got
        return got

    def weights(self, key: str, base: dict) -> dict:
        """Limit-share weights: Claude's (`base`) for an unpriced model, the price ratio (a miss token is 1) for a priced one."""
        if not key:
            return base
        p = self.prices[key]
        return {"inp": 1.0, "out": p["out"] / p["miss"], "cw1h": 1.0, "cw5m": 1.0, "cr": p["hit"] / p["miss"]}

    def peak(self, ts: float) -> bool:
        t = dt.datetime.fromtimestamp(ts, dt.timezone.utc)
        return t.weekday() in self.weekdays and any(a <= t.hour < b for a, b in self.hours)

    def cost(self, key: str, inp=0, out=0, cr=0, cw=0, ts: float = 0) -> float:
        """USD for the tokens of one answer (or a quarter-hour of them) answered at `ts`."""
        p = self.prices[key]
        usd = (cr * p["hit"] + (inp + cw) * p["miss"] + out * p["out"]) / 1e6
        return usd if self.peak(ts) else usd * self.factor

    def output_cost(self, key: str, out=0, ts: float = 0) -> float:
        """USD of the output tokens only at `ts` (peak / off-peak applied) — the `out` part of `cost`."""
        p = self.prices[key]
        usd = out * p["out"] / 1e6
        return usd if self.peak(ts) else usd * self.factor

    def sql_eq(self, w: dict) -> str:
        """The weighted sum over events as an SQL expression (grouped queries); needs `fam(model)` registered."""
        def one(x):
            return "inp*%r+out*%r+cw1h*%r+cw5m*%r+cr*%r" % (x["inp"], x["out"], x["cw1h"], x["cw5m"], x["cr"])
        if not self.prices:
            return "SUM(inp)*%r+SUM(out)*%r+SUM(cw1h)*%r+SUM(cw5m)*%r+SUM(cr)*%r" % (w["inp"], w["out"], w["cw1h"], w["cw5m"], w["cr"])
        cases = "".join(" WHEN '%s' THEN %s" % (k.replace("'", "''"), one(self.weights(k, w))) for k in sorted(set(self.prefixes.values())))
        return "SUM(CASE fam(model)%s ELSE %s END)" % (cases, one(w))


def weighted(inp=0, out=0, cw1h=0, cw5m=0, cr=0, w: dict | None = None) -> float:
    w = w or WEIGHTS
    return inp * w["inp"] + out * w["out"] + cw1h * w["cw1h"] + cw5m * w["cw5m"] + cr * w["cr"]
