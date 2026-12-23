"""Документы для вкладки панели: чтение текстового файла из домашнего каталога (только чтение, без кэша).

`GET /api/doc?path=…` → `{path, name, size, mtime, content}` или `{error, path, name, size, mtime}`.
Путь — абсолютный или `~/…`; после realpath файл обязан быть под домашним каталогом пользователя панели
(симлинк наружу не пройдёт). Только текст: бинарник (NUL в байте) и файл больше MAX байт — ошибка с именем
и размером. `mtime` — секунды эпохи.
"""
import os

MAX = 2 * 1024 * 1024          # 2 MB: документ читается целиком и отдаётся вкладкой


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
