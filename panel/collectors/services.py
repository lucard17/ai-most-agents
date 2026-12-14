"""Службы пользователя (systemd --user) и сайты личного nginx (conf.d/*.conf: server_name и порт upstream)."""
import glob, os, re, subprocess

NGINX_CONF = os.path.expanduser("~/p/l17/my-workbench/nginx/conf.d")


def parse_units(text):
    """`systemctl --user list-units --type=service --all --no-legend --plain` → [{unit, load, active, sub, desc}] (сначала упавшие)."""
    out = []
    for ln in text.splitlines():
        p = ln.split(None, 4)
        if len(p) >= 4 and p[0].endswith(".service"):
            out.append({"unit": p[0][:-8], "load": p[1], "active": p[2], "sub": p[3], "desc": p[4] if len(p) > 4 else ""})
    order = {"failed": 0, "activating": 1, "active": 2}
    return sorted(out, key=lambda u: (order.get(u["active"], 3), u["unit"]))


def units():
    try:
        t = subprocess.run(["systemctl", "--user", "list-units", "--type=service", "--all", "--no-legend", "--plain"],
                           capture_output=True, text=True, timeout=6).stdout
    except (OSError, subprocess.TimeoutExpired):
        return []
    return parse_units(t)


def sites(conf_dir=None):
    out = []
    for f in sorted(glob.glob(os.path.join(conf_dir or NGINX_CONF, "*.conf"))):
        s = open(f, errors="replace").read()
        names = re.findall(r"server_name\s+([^;]+);", s)
        ups = re.findall(r"proxy_pass\s+https?://([\w.\-]+:\d+)", s)
        out.append({"file": os.path.basename(f), "names": " ".join(names).split(), "upstreams": sorted(set(ups))})
    return out


def build():
    return {"units": units(), "sites": sites()}
