"""Документы для вкладки панели и файлового оверлея: чтение текстового файла из домашнего каталога (только чтение, без кэша).

`GET /api/doc?path=…[&node=<узел>]` → `{path, name, size, mtime, content}` или `{error, path, name, size, mtime}`.
Путь — абсолютный или `~/…`; после realpath файл обязан быть под домашним каталогом пользователя панели
(симлинк наружу не пройдёт). Только текст: бинарник (NUL в байте) и файл больше MAX байт — ошибка с именем
и размером. `mtime` — секунды эпохи. С `node=` файл читает сам узел своей командой `doc` из конфига панели
(`nodes.load_config`; `{path}` — абсолютный путь на узле), ответ проверяется по полям (read_remote).
"""
import fnmatch, json, os, subprocess

MAX = 2 * 1024 * 1024          # 2 MB: документ читается целиком и отдаётся вкладкой
NODE_TIMEOUT = 15
NODE_MAX_OUT = MAX + 1024 * 1024


SECRET_DIRS = (".ssh", ".gnupg", os.path.join(".config", "aimost", "bots"))
SECRET_WORDS = ("key", "token", "secret")


def _is_secret(p, home):
    """A path the panel must not serve: credentials, keys, tokens (checked on the real path, before any read)."""
    rel = os.path.relpath(p, home)
    parts = rel.split(os.sep)
    name = parts[-1].lower()
    for d in SECRET_DIRS:
        dp = d.split(os.sep)
        if parts[:len(dp)] == dp:
            return True
    if len(parts) >= 4 and parts[:2] == [".config", "providers"] and "key" in parts[3:]:
        return True
    if name == ".env" or fnmatch.fnmatch(name, "*.env") or name == ".netrc" or name.startswith("credentials"):
        return True
    try:
        st = os.stat(p)
    except OSError:
        return False
    return (st.st_mode & 0o077) == 0 and any(w in name for w in SECRET_WORDS)


def read(path):
    raw = (path or "").strip() if isinstance(path, str) else ""
    if not raw:
        return {"error": "нужен путь к документу"}
    if not (raw.startswith("/") or raw.startswith("~/")):
        return {"error": "нужен абсолютный путь (или ~/…)", "path": raw}
    home = os.path.realpath(os.path.expanduser("~"))
    try:
        p = os.path.realpath(os.path.expanduser(raw))
    except (OSError, ValueError):
        return {"error": "неверный путь", "path": raw}
    if p != home and not p.startswith(home + os.sep):
        return {"error": "только файлы в домашнем каталоге", "path": raw}
    name = os.path.basename(p) or p
    if _is_secret(p, home):
        return {"error": "secret file — not shown", "path": raw}
    try:
        st = os.stat(p)
    except OSError:
        return {"error": "файл не найден", "path": p, "name": name}
    meta = {"path": p, "name": name, "size": st.st_size, "mtime": int(st.st_mtime)}
    if os.path.isdir(p):
        return {"error": "это каталог", **meta}
    if not os.path.isfile(p):
        return {"error": "не обычный файл", **meta}
    if st.st_size > MAX:
        return {"error": "файл больше %d МБ — не показан" % (MAX // (1024 * 1024)), **meta}
    try:
        with open(p, "rb") as f:
            data = f.read(MAX + 1)
    except OSError:
        return {"error": "не удалось прочитать файл", **meta}
    if len(data) > MAX:
        return {"error": "файл больше %d МБ — не показан" % (MAX // (1024 * 1024)), **meta}
    if b"\x00" in data:
        return {"error": "двоичный файл — не показан", **meta}
    return {**meta, "content": data.decode("utf-8", errors="replace")}


def read_remote(node, path):
    """Документ удалённого узла: команда `doc` из конфига узла (nodes.load_config) с `{path}` (абсолютный путь на узле)
    печатает тот же JSON, что read(); ответ проверяется по полям, лишнее не передаётся."""
    from . import nodes
    raw = (path or "").strip() if isinstance(path, str) else ""
    if not raw or not raw.startswith("/"):
        return {"error": "нужен абсолютный путь (или ~/…)", "path": raw, "node": node}
    tpl = (nodes.load_config().get(str(node or "")) or {}).get("doc")
    if not tpl:
        return {"error": "у узла %s не задана команда doc" % node, "path": raw, "node": node}
    try:
        argv = nodes.expand_doc(tpl, raw)
        r = subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True, timeout=NODE_TIMEOUT)
    except ValueError:
        return {"error": "неверный путь", "path": raw, "node": node}
    except (OSError, subprocess.SubprocessError):
        return {"error": "команда doc узла не сработала", "path": raw, "node": node}
    out = r.stdout[:NODE_MAX_OUT + 1]
    if r.returncode != 0 or not out:
        return {"error": "команда doc узла не сработала", "path": raw, "node": node}
    if len(out) > NODE_MAX_OUT:
        return {"error": "файл больше %d МБ — не показан" % (MAX // (1024 * 1024)), "path": raw, "node": node}
    try:
        j = json.loads(out.decode("utf-8", "replace"))
    except ValueError:
        j = None
    if not isinstance(j, dict):
        return {"error": "узел вернул не тот ответ", "path": raw, "node": node}
    res = {"path": str(j.get("path") or raw)[:500], "name": str(j.get("name") or os.path.basename(raw))[:200], "node": node}
    for k in ("size", "mtime"):
        if isinstance(j.get(k), int) and not isinstance(j.get(k), bool):
            res[k] = j[k]
    if isinstance(j.get("error"), str):
        return {**res, "error": j["error"][:300]}
    c = j.get("content")
    if not isinstance(c, str):
        return {**res, "error": "узел не вернул текст"}
    if len(c.encode("utf-8", "replace")) > MAX:
        return {**res, "error": "файл больше %d МБ — не показан" % (MAX // (1024 * 1024))}
    if "\x00" in c:
        return {**res, "error": "двоичный файл — не показан"}
    res["content"] = c
    return res
