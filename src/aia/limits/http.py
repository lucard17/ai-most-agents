"""aia.limits — one HTTP GET returning JSON for the source adapters (opener, proxy, retry)."""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from typing import Optional


UA = "aia-limits"
TIMEOUT = 20


RETRY_ATTEMPTS = 3     # a transient network failure of one poll is retried with a doubling pause
RETRY_PAUSE = 0.4      # seconds before the second attempt (0.4, 0.8, ...)


def _get_json(url: str, key: str = "", timeout: float = TIMEOUT, direct: bool = False, proxy: str = "",
              attempts: Optional[int] = None, pause: Optional[float] = None):
    """(parsed JSON, "") or (None, one-line reason). The key is only in the Authorization header; the error names the
    HTTP code or the exception type, never the request. `proxy` — go through this HTTP proxy (a provider's own
    `proxy`); `direct` — bypass any environment proxy. A transient network failure (URLError, OSError/TimeoutError,
    HTTP 429 or 5xx) is retried `attempts` times (default RETRY_ATTEMPTS) with a doubling pause (RETRY_PAUSE); a
    client error or a bad JSON answer is returned at once."""
    headers = {"Accept": "application/json", "User-Agent": UA}
    if key:
        headers["Authorization"] = "Bearer " + key
    tries = max(1, int(RETRY_ATTEMPTS if attempts is None else attempts))
    nap = RETRY_PAUSE if pause is None else float(pause)
    err = ""
    for i in range(tries):
        if i:
            time.sleep(nap * (2 ** (i - 1)))
        try:
            req = urllib.request.Request(url, headers=headers)
            if proxy:
                opener = urllib.request.build_opener(urllib.request.ProxyHandler({"http": proxy, "https": proxy}))
            elif direct:
                opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            else:
                opener = urllib.request.build_opener()
            with opener.open(req, timeout=timeout) as r:
                raw = r.read(400_000)
            data = json.loads(raw.decode("utf-8", "replace") or "{}")
            return data, ""
        except urllib.error.HTTPError as e:
            try:
                e.close()
            except Exception:
                pass
            err = "HTTP %d" % e.code
            if e.code in (429, 500, 502, 503, 504) and i + 1 < tries:
                continue
            return None, err
        except urllib.error.URLError as e:
            reason = getattr(e, "reason", None)
            err = type(reason).__name__ if isinstance(reason, BaseException) else type(e).__name__
            if i + 1 < tries:
                continue
            return None, err
        except ValueError as e:                   # a broken JSON answer is not a network blip
            return None, type(e).__name__
        except OSError as e:
            err = type(e).__name__
            if i + 1 < tries:
                continue
            return None, err
    return None, err or "error"
