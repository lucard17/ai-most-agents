"""Long actions (up, restart, close) run in a thread: a restart takes longer than a reverse proxy waits for an answer
(nginx: 60 s), so the page gets a job id at once and asks for the result with GET /api/job."""
import os, subprocess, threading, time

from .cache import _lock

_jobs = {}
LONG_ACTIONS = ("up", "restart", "close")


def start_job(fn, on_done=None):
    """Run `fn` in a thread; `on_done()` is called when it finished without a failing rc."""
    now = time.time()
    with _lock:
        for k in [k for k, v in _jobs.items() if v["done"] and now - v["ts"] > 600]:
            del _jobs[k]
        jid = os.urandom(8).hex()
        _jobs[jid] = job = {"done": False, "result": None, "ts": now}

    def work():
        try:
            res = fn()
        except subprocess.TimeoutExpired:
            res = {"rc": 124, "out": "команда не завершилась за 2 минуты"}
        except Exception as e:
            res = {"rc": 1, "out": f"ошибка: {type(e).__name__}"}
        with _lock:
            job["result"], job["done"], job["ts"] = res, True, time.time()
        if isinstance(res, dict) and not res.get("rc") and on_done:
            on_done()
    threading.Thread(target=work, daemon=True).start()
    return jid


def state(jid):
    """The answer of GET /api/job: {"done": True, **result} / {"done": False} / None for an unknown id."""
    with _lock:
        job = _jobs.get(jid)
        return None if job is None else ({"done": True, **job["result"]} if job["done"] else {"done": False})
