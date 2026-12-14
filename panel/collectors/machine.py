"""Машина: память, swap, загрузка, GPU (amdgpu sysfs), диск, температура CPU, число контейнеров docker. История — раз в минуту в SQLite
(~/.local/state/agents-web/panel.db, таблица machine; хранится 14 суток). Всё — чтение /proc и /sys, без sudo."""
import glob, os, shutil, sqlite3, subprocess, threading, time

KEYS = ("mem_used", "mem_total", "swap_used", "load1", "gpu_busy", "vram_used", "vram_total", "disk_used", "disk_total", "cpu_temp", "psi_mem", "containers")


def _read(path, default=None):
    try:
        return open(path).read().strip()
    except OSError:
        return default


def meminfo(text=None):
    m = {}
    for ln in (text if text is not None else _read("/proc/meminfo", "")).splitlines():
        k, _, v = ln.partition(":")
        if v.split():
            m[k] = int(v.split()[0]) * 1024
    return m


def sample(root="/"):
    m = meminfo()
    d = {"mem_total": m.get("MemTotal"), "mem_used": (m["MemTotal"] - m["MemAvailable"]) if "MemAvailable" in m else None,
         "swap_used": (m["SwapTotal"] - m["SwapFree"]) if "SwapTotal" in m else None}
    la = _read("/proc/loadavg", "")
    d["load1"] = float(la.split()[0]) if la else None
    g = glob.glob("/sys/class/drm/card*/device/gpu_busy_percent")
    if g:
        base = os.path.dirname(g[0])
        d["gpu_busy"] = int(_read(g[0], 0))
        d["vram_used"] = int(_read(base + "/mem_info_vram_used", 0))
        d["vram_total"] = int(_read(base + "/mem_info_vram_total", 0))
    du = shutil.disk_usage(root)
    d["disk_used"], d["disk_total"] = du.used, du.total
    for h in glob.glob("/sys/class/hwmon/hwmon*"):
        if _read(h + "/name") == "k10temp":
            t = _read(h + "/temp1_input")
            d["cpu_temp"] = int(t) / 1000 if t else None
    psi = _read("/proc/pressure/memory", "")
    if psi.startswith("some"):
        d["psi_mem"] = float(psi.split()[1].split("=")[1])
    try:
        d["containers"] = len(subprocess.run(["docker", "ps", "-q"], capture_output=True, text=True, timeout=4).stdout.split())
    except (OSError, subprocess.TimeoutExpired):
        pass
    return d


def connect(c):
    c.execute("CREATE TABLE IF NOT EXISTS machine(ts INTEGER PRIMARY KEY, " + ", ".join(f"{k} REAL" for k in KEYS) + ")")


def record(c, now=None, s=None):
    s = s or sample()
    ts = int((now or time.time()) // 60 * 60)
    c.execute("INSERT OR REPLACE INTO machine VALUES(?," + ",".join("?" * len(KEYS)) + ")", (ts, *[s.get(k) for k in KEYS]))
    c.execute("DELETE FROM machine WHERE ts<?", (ts - 14 * 86400,))
    c.commit()


def history(c, hours=24, now=None):
    now = int(now or time.time())
    rows = c.execute("SELECT ts, " + ", ".join(KEYS) + " FROM machine WHERE ts>=? ORDER BY ts", (now - hours * 3600,)).fetchall()
    return [dict(zip(("ts",) + KEYS, r)) for r in rows]


def start_background(c, every=60):
    connect(c)
    def loop():
        while True:
            try:
                record(c)
            except Exception:
                pass
            time.sleep(every)
    threading.Thread(target=loop, daemon=True).start()
