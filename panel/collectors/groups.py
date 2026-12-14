"""Категории агентов — свободные метки панели, одинаковые для zellij и tmux (l17 14.12: «куда хочу перенести, туда и переношу; какие хочу группы, такие создаю»).

Хранится в panel.db (registry.py): {"order": [имена групп по порядку], "assign": {агент: группа}}. Агент без записи — в группе «Без категории».
Группа не связана ни с сессией zellij, ни с сессией tmux; процесс не трогает. Первый запуск: группы = имена zellij-сессий, в которых агенты сейчас.
"""
import re

UNGROUPED = "Без категории"
NAME = re.compile(r"^[^\x00-\x1f]{1,40}\Z")
AGENT = re.compile(r"^[A-Za-z0-9._-]{1,60}\Z")


def validate(d):
    """Данные из запроса → чистый вид или ValueError."""
    if not isinstance(d, dict) or not isinstance(d.get("order"), list) or not isinstance(d.get("assign"), dict):
        raise ValueError("нужны order (список) и assign (словарь)")
    order = d["order"]
    if len(order) > 60 or any(not isinstance(g, str) or not NAME.match(g) or g == UNGROUPED for g in order) or len(set(order)) != len(order):
        raise ValueError("категории: до 60, имена 1–40 знаков, без повторов и без «Без категории»")
    assign = d["assign"]
    if len(assign) > 1000 or any(not isinstance(a, str) or not AGENT.match(a) or g not in order for a, g in assign.items()):
        raise ValueError("assign: агент → существующая категория")
    out = {"order": order, "assign": assign}
    if "rank" in d:
        rank = d["rank"]
        if not isinstance(rank, list) or len(rank) > 1000 or any(not isinstance(a, str) or not AGENT.match(a) for a in rank) or len(set(rank)) != len(rank):
            raise ValueError("rank: список имён агентов без повторов")
        out["rank"] = rank
    return out


def seed(items):
    """Первичные группы из того, где агенты стоят сейчас (zellij-сессия)."""
    order, assign = [], {}
    for i in items:
        z = i.get("zsession")
        if z and NAME.match(z) and z != UNGROUPED and AGENT.match(i["name"]):
            if z not in order:
                order.append(z)
            assign[i["name"]] = z
    return {"order": order, "assign": assign}


def arrange(items, d):
    """Плоский список агентов + группы → [{name, items}]: группы по порядку (в т. ч. пустые), в конце «Без категории», если есть кому."""
    by = {g: [] for g in d["order"]}
    rest = []
    pos = {a: k for k, a in enumerate(d.get("rank") or [])}
    items = sorted(items, key=lambda i: pos.get(i["name"], len(pos)))      # sorted стабилен: непомеченные — в прежнем порядке, после помеченных
    for i in items:
        g = d["assign"].get(i["name"])
        (by[g] if g in by else rest).append(i)
    out = [{"name": g, "items": by[g]} for g in d["order"]]
    if rest:
        out.append({"name": UNGROUPED, "items": rest})
    return out
