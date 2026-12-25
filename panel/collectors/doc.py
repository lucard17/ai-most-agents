"""Документы для вкладки панели: чтение текстового файла из домашнего каталога (только чтение, без кэша).

`GET /api/doc?path=…` → `{path, name, size, mtime, content}` или `{error, path, name, size, mtime}`.
Путь — абсолютный или `~/…`; после realpath файл обязан быть под домашним каталогом пользователя панели
(симлинк наружу не пройдёт). Только текст: бинарник (NUL в байте) и файл больше MAX байт — ошибка с именем
и размером. `mtime` — секунды эпохи.
"""
import fnmatch, os

MAX = 2 * 1024 * 1024          # 2 MB: документ читается целиком и отдаётся вкладкой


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
