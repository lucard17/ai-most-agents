#!/usr/bin/env python3
"""agents-web — страница «боты и сессии»: слева категории и боты со статусом, справа живой экран выбранных вкладок (MVP, только чтение).

Данные — из tmux (окна сессии agents) и ~/.claude/sessions. Слушает 127.0.0.1:8767 (за nginx — agents.localhost); принимает только Host agents.localhost / localhost / 127.0.0.1 (защита от DNS rebinding).
Чтение — GET; записи: раскладки, категории, действия. Состояние страницы — в URL (#open=имя,имя), перезагрузка его восстанавливает.
Этот файл — маршруты (таблицы GET_ROUTES / POST_ROUTES), проверка Host/Origin и склейка; дерево и читатели процессов — `collectors/tree.py`, кэш — `collectors/cache.py`, долгие задания — `collectors/jobs.py`.
Run: python3 agents-web/server.py [порт]   (служба — systemd/agents-web.service)
"""
import json, os, queue, re, subprocess, sys, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import unquote

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
from collectors import agent as agent_card, attention, actions, groups, registry, deepseek as cdeepseek, proxy as cproxy, models as cmodels, nodes as cnodes, limits as climits, usage_providers as cusageprov, usage_roles as cusageroles, session_mode as csessionmode, asks as casks, inbox_mode as cinboxmode, events as cevents, doc as cdoc, adapters, status as sts
from collectors import tree as ctree, jobs as cjobs, manifest as cmanifest, openlink
from collectors.cache import _cache, _lock, cached
from collectors.tree import sess_index, tmux_items, ctx_pct, log_model, unread, _mark_name   # the readers live in collectors/tree.py
import store
import urllib.request

HERE = os.path.dirname(os.path.realpath(__file__))
PORT = int(sys.argv[1]) if len(sys.argv) > 1 and sys.argv[1].isdigit() else 8767
WEB = os.path.join(HERE, "web")
MIME = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".mjs": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8", ".svg": "image/svg+xml"}
HOSTS = {"agents.localhost", "localhost", "127.0.0.1"}
DB = None                                             # SQLite of the panel (opened in __main__)
POLL = None                                           # cnodes.Poller of the configured remote nodes (started in __main__); None — no nodes
EVENTS = cevents.Bus()                                # SSE: подписчики /api/events и события изменений
WATCH = None                                          # cevents.Watcher (сторож источников), поднят в __main__
LONG_ACTIONS = cjobs.LONG_ACTIONS


def start_job(fn):
    def done():
        _cache.pop("tree", None)
        EVENTS.publish(["tree"])                     # долгое действие кончилось — страницы узнают сразу
    return cjobs.start_job(fn, done)


def build_tree():
    """The agent tree (`collectors/tree.py`) over this server's database, node poller and readers (looked up here, so a test can replace them)."""
    t = ctree.build_tree(DB, POLL, lambda: sess_index(), lambda idx: tmux_items(idx))
    try:                                                # the badge "❓ N" of open questions (ai-most's registry; failure — no badge)
        asks = casks.latest()["asks"]
        if asks:
            idx = sess_index()
            casks.attach([i for g in t["groups"] for i in g["items"]], asks, lambda n: (idx.get(n) or {}).get("sid"))
    except Exception:
        pass
    return t


NOTIF_LOG = os.path.expanduser("~/.local/state/notif-log/log.jsonl")
_LIMITS_PROBE = {"t": 0.0, "sig": None}
LIMITS_PROBE_EVERY = 5.0                              # лимиты меняются редко: их отпечаток — не чаще раза в 5 с


def _stat_sig(paths):
    """Отпечаток файлов [mtime_ns, size]; нет файла — null."""
    out = []
    for p in paths:
        try:
            st = os.stat(p)
            out.append([int(st.st_mtime_ns), st.st_size])
        except OSError:
            out.append(None)
    return json.dumps(out, separators=(",", ":"))


def _tree_sig(tree):
    """Отпечаток дерева для события: без тикающих во времени полей (ts, idle, age) — остальное видно глазом."""
    def clean(x):
        if isinstance(x, dict):
            return {k: clean(v) for k, v in x.items() if k not in ("ts", "idle", "age")}
        if isinstance(x, list):
            return [clean(v) for v in x]
        return x
    return json.dumps(clean(tree), ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _usage_sig():
    from aia import limits, usage
    return _stat_sig([usage.db_path(), limits.history_path()])


def probe():
    """Отпечатки тем для SSE-сторожа (events.Watcher): свежий снимок источников; сбой одного — нет его темы."""
    out = {}
    try:
        out["tree"] = _tree_sig(cached("tree", 2, build_tree)) + "|" + _stat_sig([NOTIF_LOG])
    except Exception:
        pass
    now = time.time()
    if _LIMITS_PROBE["sig"] is None or now - _LIMITS_PROBE["t"] >= LIMITS_PROBE_EVERY:
        try:
            d = dict(climits.data())
            d.pop("at", None)                        # часы вызова, не данные
            _LIMITS_PROBE["sig"] = json.dumps(d, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
            _LIMITS_PROBE["t"] = now
        except Exception:
            pass
    if _LIMITS_PROBE["sig"] is not None:
        out["limits"] = _LIMITS_PROBE["sig"]
    try:
        root = str(cinboxmode.inbox_dir())
        out["mode"] = _stat_sig([os.path.join(root, ".global-mode")])
    except Exception:
        pass
    try:
        out["usage"] = _usage_sig()
    except Exception:
        pass
    return out


def on_change(topics):
    """Событие сторожа: сбросить кэши затронутых тем, чтобы страница по событию получила свежий ответ."""
    with _lock:
        for k in list(_cache):
            name = k[0] if isinstance(k, tuple) else k
            if "tree" in topics and name in ("tree", "cfg"):
                _cache.pop(k, None)
            if "limits" in topics and name == "limits":
                _cache.pop(k, None)
            if ("usage" in topics or "limits" in topics) and name in ("ds", "role", "usage-providers", "usage-provider", "usage-roles", "models"):
                _cache.pop(k, None)
            if "mode" in topics and name == "session-mode":
                _cache.pop(k, None)


def remote_item(name):
    """The tree item of a remote agent by its (display) name, else None."""
    for g in cached("tree", 2, build_tree)["groups"]:
        for i in g["items"]:
            if i["name"] == name and i.get("remote"):
                return i
    return None


def read_layouts():
    return registry.get_layouts(DB)


def write_layouts(d):
    registry.set_layouts(DB, d)


DASH = "http://127.0.0.1:8765"


def role_data(name, days):
    """JSON страницы роли дашборда aia (`aia dashboard`, 127.0.0.1:8765, Host usage.localhost). Пусто/ошибка — {}."""
    req = urllib.request.Request(f"{DASH}/api/role?name={name}&days={days}", headers={"Host": "usage.localhost"})
    try:
        return urllib.request.urlopen(req, timeout=30).read().decode("utf-8")
    except Exception:
        return "{}"

# ---- GET handlers: `fn(h, q)` — h is the request handler (`h._send`), q the query dict ----

def _days30(h, q):
    """`days` of the usage pages: 1..30, a non-number is a 400 (returns None after answering)."""
    try:
        return min(max(int(q.get("days", "3")), 1), 30)
    except ValueError:
        h._send(400, "bad days", "text/plain")
        return None


def get_tree(h, q):
    return h._send(200, json.dumps(cached("tree", 2, build_tree), ensure_ascii=False))


def get_role(h, q):                                    # расход и пробуждения — из дашборда aia (его база, не своя)
    name = unquote(q.get("name", ""))
    if not re.match(r"^[A-Za-z0-9._-]{1,60}\Z", name):
        return h._send(400, "bad name", "text/plain")
    try:
        days = int(q.get("days", "3"))
    except ValueError:
        days = 3
    days = days if 1 <= days <= 365 else (365 if days > 365 else 3)
    return h._send(200, cached(("role", name, days), 15, lambda: role_data(name, days)))


def get_deepseek(h, q):                                # баланс DeepSeek и расход за 24 ч: по балансу и по нашему счёту; без ключа сеть не трогаем
    def ds():
        cdeepseek.sample(DB)
        return json.dumps(cdeepseek.data(DB))
    return h._send(200, cached("ds", 30, ds))


def get_proxy(h, q):                                   # прокси-failover: как `aia proxy status --json` (GET /__status), кэш 15 с
    return h._send(200, json.dumps(cached("proxy", 15, cproxy.data), ensure_ascii=False))


def get_limits(h, q):                                  # лимиты подписок: слой aia limits и его кэш (limits.max_age); ошибка слоя — поле error, не 500
    # one cache entry "limits" holds the dict (Attention reads it too): serialise here, never cache the JSON under it
    return h._send(200, json.dumps(cached("limits", 30, climits.data), ensure_ascii=False))


def get_session_mode(h, q):                            # глобальный режим ящика ai-most: `aimost inbox global-mode --json`, кэш 5 с
    return h._send(200, cached("session-mode", 5, lambda: json.dumps(csessionmode.state(), ensure_ascii=False)))


def get_usage_providers(h, q):                         # расход по провайдерам/семействам за период: база расхода aia, только чтение; кэш 60 с
    days = _days30(h, q)
    if days is None:
        return
    return h._send(200, cached(("usage-providers", days), 60, lambda: json.dumps(cusageprov.data(days))))


def get_usage_provider(h, q):                          # один провайдер: модели, дни, peak/off-peak — база расхода aia, только чтение
    alias = unquote(q.get("alias", ""))
    if not re.match(r"^[A-Za-z0-9._()-]{1,60}\Z", alias):
        return h._send(400, "bad alias", "text/plain")
    days = _days30(h, q)
    if days is None:
        return
    return h._send(200, cached(("usage-provider", alias, days), 60, lambda: json.dumps(cusageprov.provider(alias, days))))


def get_usage_roles(h, q):                             # расход ролей за период: $ и % от подписки — те же числа, что aia usage report
    days = _days30(h, q)
    if days is None:
        return
    return h._send(200, cached(("usage-roles", days), 60, lambda: json.dumps(cusageroles.data(days), ensure_ascii=False)))


def get_models(h, q):                                  # расход всех ролей по моделям: база расхода aia, только чтение; кэш 60 с
    days = _days30(h, q)
    if days is None:
        return
    return h._send(200, cached(("models", days), 60, lambda: json.dumps(cmodels.data(days))))


def get_providers(h, q):                               # алиасы для кнопок «поднять / перезапустить на …»
    return h._send(200, json.dumps(actions.providers()))


def get_provider_sessions(h, q):                       # {алиас: [имена]} — живые сессии, стоящие на провайдере сейчас
    return h._send(200, json.dumps(actions.provider_sessions(cached("tree", 2, build_tree)), ensure_ascii=False))


def get_identities(h, q):                              # имена учёток-обёрток для выпадающих списков
    return h._send(200, json.dumps(actions.identities()))


def get_identity_check(h, q):                          # контракт обёртки (AIA_INNER) по имени учётки: {ok, missing}
    try:
        return h._send(200, json.dumps(actions.identity_check(q.get("name", "")), ensure_ascii=False))
    except ValueError as e:
        return h._send(400, json.dumps({"error": str(e)}, ensure_ascii=False))


def get_provider_models(h, q):                         # {алиас: [модель, …]} из профилей провайдеров
    return h._send(200, json.dumps(actions.provider_models()))


def get_provider_defaults(h, q):                       # {алиас: модель по умолчанию} — профиль / объект конфига / sonnet
    return h._send(200, json.dumps(actions.provider_defaults()))


def get_roles(h, q):                                   # roles for the «new agent» form: *.md of the aia tab.agent_dirs
    return h._send(200, json.dumps(actions.list_roles(), ensure_ascii=False))


def get_doc(h, q):                                     # документ: текст из домашнего каталога или узла (node=), без кэша
    node = unquote(q.get("node", ""))
    if node:
        return h._send(200, json.dumps(cdoc.read_remote(node, unquote(q.get("path", ""))), ensure_ascii=False))
    return h._send(200, json.dumps(cdoc.read(unquote(q.get("path", ""))), ensure_ascii=False))


def get_actions(h, q):                                 # журнал действий панели
    return h._send(200, json.dumps({"actions": registry.recent(DB, 50)}, ensure_ascii=False))


def get_agents(h, q):                                  # для агентов: кто жив, где, в каком статусе (только чтение)
    return h._send(200, json.dumps({"agents": agent_card.flat(cached("tree", 2, build_tree))}, ensure_ascii=False))


def get_groups(h, q):
    cached("tree", 2, build_tree)                      # первый запуск заводит файл групп
    return h._send(200, json.dumps(registry.get_groups(DB), ensure_ascii=False))


def get_attention(h, q):
    lim = cached("limits", 30, climits.data)
    return h._send(200, json.dumps(attention.build(cached("tree", 2, build_tree),
                                                   limits=lim.get("subscriptions") or [],
                                                   alert_after=climits.alert_after(),
                                                   asks=casks.latest()), ensure_ascii=False))


def get_asks(h, q):                                    # open questions of agents (ai-most's registry); ?name= — one session's
    d = casks.latest()
    name = unquote(q.get("name", ""))
    if name:
        idx = sess_index()
        d = dict(d, asks=casks.for_item(d["asks"], name, (idx.get(name) or {}).get("sid")))
    return h._send(200, json.dumps(d, ensure_ascii=False))


def get_ask(h, q):                                     # one question, on demand: `aimost ask show`
    a = casks.show(unquote(q.get("q", "")))
    return h._send(200 if a else 404, json.dumps(a or {"error": "нет такого вопроса"}, ensure_ascii=False))


def get_agent(h, q):
    name = unquote(q.get("name", ""))
    known = {i["name"] for g in cached("tree", 2, build_tree)["groups"] for i in g["items"]}
    if name not in known:
        return h._send(404, "no such agent", "text/plain")
    if remote_item(name):
        return h._send(200, json.dumps(agent_card.remote_card(remote_item(name)), ensure_ascii=False))
    it = next((i for g in cached("tree", 2, build_tree)["groups"] for i in g["items"] if i["name"] == name), {})
    mc = adapters.card_extra(name, it)
    return h._send(200, json.dumps(agent_card.card(name, it, mc), ensure_ascii=False))


def get_agent_view(h, q):                              # the agent as the core assembles it (`aia agent show --json`): manifest, desired state, plugins, reconcile verdict
    name = unquote(q.get("name", ""))
    if not cmanifest.valid_name(name):
        return h._send(400, json.dumps({"error": "неверное имя агента"}, ensure_ascii=False))
    actions._ensure_path()
    return h._send(200, json.dumps(cached(("agent-view", name), 3, lambda: cmanifest.view(name)), ensure_ascii=False, default=str))


def get_job(h, q):                                     # result of a long action started by POST /api/action ({"job": id})
    out = cjobs.state(q.get("id", ""))
    if out is None:
        return h._send(404, json.dumps({"error": "такой задачи нет"}, ensure_ascii=False))
    return h._send(200, json.dumps(out, ensure_ascii=False))


def get_session_config(h, q):                          # the configuration form of one local session: `aia session show` in process, cached 3 s
    name = unquote(q.get("name", ""))
    if not actions.NAME.match(name):
        return h._send(400, json.dumps({"error": "неверное имя"}, ensure_ascii=False))
    items = [i for g in cached("tree", 2, build_tree)["groups"] for i in g["items"]]
    it = next((i for i in items if i["name"] == name), None)
    if it is None:
        return h._send(404, json.dumps({"error": "такого агента нет"}, ensure_ascii=False))
    if it.get("remote"):
        return h._send(400, json.dumps({"error": "удалённый агент: настройки его сессии здесь не меняются"}, ensure_ascii=False))
    if it.get("launcher") in adapters.NAMES:
        return h._send(400, json.dumps({"error": "%s не сессия Claude: настроек сессии у неё нет" % it.get("launcher")}, ensure_ascii=False))
    try:
        return h._send(200, json.dumps(cached(("cfg", name), 3, lambda: actions.session_show(name)), ensure_ascii=False))
    except LookupError:
        return h._send(404, json.dumps({"error": "у сессии ещё нет рецепта — он появляется при первом запуске"}, ensure_ascii=False))


def get_layouts(h, q):
    return h._send(200, json.dumps(read_layouts(), ensure_ascii=False))


GET_ROUTES = {
    "/api/events": lambda h, q: h._events(),
    "/api/tree": get_tree,
    "/api/role": get_role,
    "/api/deepseek": get_deepseek,
    "/api/limits": get_limits,
    "/api/proxy": get_proxy,
    "/api/session-mode": get_session_mode,
    "/api/usage-providers": get_usage_providers,
    "/api/usage-provider": get_usage_provider,
    "/api/usage-roles": get_usage_roles,
    "/api/models": get_models,
    "/api/providers": get_providers,
    "/api/provider-sessions": get_provider_sessions,
    "/api/identities": get_identities,
    "/api/identity-check": get_identity_check,
    "/api/provider-models": get_provider_models,
    "/api/provider-defaults": get_provider_defaults,
    "/api/roles": get_roles,
    "/api/doc": get_doc,
    "/api/actions": get_actions,
    "/api/agents": get_agents,
    "/api/groups": get_groups,
    "/api/attention": get_attention,
    "/api/asks": get_asks,
    "/api/ask": get_ask,
    "/api/agent": get_agent,
    "/api/agent/view": get_agent_view,
    "/api/job": get_job,
    "/api/session-config": get_session_config,
    "/api/layouts": get_layouts,
}


# ---- POST handlers: `fn(h)`; the body is read by `_body(h, limit)` ----

def _body(h, limit):
    return json.loads(h.rfile.read(min(int(h.headers.get("Content-Length") or 0), limit)) or b"{}")


def post_session_mode(h):                              # глобальный режим ящика: `aimost inbox global-mode <value>`
    try:
        b = _body(h, 4000)
        value = str(b.get("value") or "")
        if value not in csessionmode.VALUES:
            return h._send(400, json.dumps({"error": "режим: off, cli, auto или chat"}, ensure_ascii=False))
        r = csessionmode.set_value(value)
        _cache.pop("session-mode", None)
        _cache.pop("tree", None)
        EVENTS.publish(["mode", "tree"])
        return h._send(200, json.dumps(r, ensure_ascii=False))
    except ValueError as e:
        return h._send(400, json.dumps({"error": str(e)}, ensure_ascii=False))
    except Exception as e:
        return h._send(500, f"error: {type(e).__name__}", "text/plain")


def post_ask_answer(h):                                # {q, part, option|text} → `aimost ask answer … --where panel`; ai-most decides, its result goes back as is
    try:
        b = _body(h, 8000)
        r = casks.answer(b.get("q"), b.get("part", 1), b.get("option"), b.get("text"))
        casks.invalidate()
        _cache.pop("tree", None)
        EVENTS.publish(["tree"])
        return h._send(200, json.dumps(r, ensure_ascii=False))
    except ValueError as e:
        return h._send(400, json.dumps({"error": str(e)}, ensure_ascii=False))
    except Exception as e:
        return h._send(500, f"error: {type(e).__name__}", "text/plain")


def post_groups(h):
    try:
        registry.set_groups(DB, _body(h, 100_000),
                            {i["name"] for g in cached("tree", 2, build_tree)["groups"] for i in g["items"]})
        _cache.pop("tree", None)
        EVENTS.publish(["tree"])
        return h._send(200, "{}")
    except registry.Conflict as e:
        return h._send(409, json.dumps({"error": str(e), "groups": registry.get_groups(DB)}, ensure_ascii=False))
    except ValueError as e:
        return h._send(400, json.dumps({"error": str(e)}, ensure_ascii=False))
    except Exception as e:
        return h._send(500, f"error: {type(e).__name__}", "text/plain")


def post_agent_new(h):
    try:
        b = _body(h, 4000)
        idx = sess_index()
        taken = {i["name"] for g in cached("tree", 2, build_tree)["groups"] for i in g["items"]} | set(idx) | {i["name"] for i in tmux_items(idx)}
        try:
            r = actions.run_new(str(b.get("kind")), str(b.get("name") or ""), str(b.get("role") or ""), str(b.get("dir") or ""), str(b.get("provider") or ""),
                                b.get("dry") is not False, taken, DB, model=str(b.get("model") or ""), identity=str(b.get("identity") or ""))
            _cache.pop("tree", None)
            if b.get("dry") is False:
                EVENTS.publish(["tree"])
        except ValueError as e:
            return h._send(400, json.dumps({"error": str(e)}, ensure_ascii=False))
        return h._send(200, json.dumps(r, ensure_ascii=False))
    except subprocess.TimeoutExpired:
        return h._send(504, json.dumps({"error": "команда не завершилась за 2 минуты"}, ensure_ascii=False))
    except Exception as e:
        return h._send(500, f"error: {type(e).__name__}", "text/plain")


def post_agent_set(h):                                 # edit the manifest: the core's `apply_set` (one write path, commits by itself)
    try:
        b = _body(h, 12000)
        name = str(b.get("name") or "")
        if not cmanifest.valid_name(name):
            return h._send(400, json.dumps({"error": "неверное имя агента"}, ensure_ascii=False))
        actions._ensure_path()
        try:
            r = cmanifest.set_items(name, b.get("items"))
        except cmanifest.Busy as e:
            return h._send(409, json.dumps({"error": str(e)}, ensure_ascii=False))
        except ValueError as e:
            return h._send(400, json.dumps({"error": str(e)}, ensure_ascii=False))
        finally:
            _cache.pop(("agent-view", name), None)
            _cache.pop(("cfg", name), None)
        _cache.pop("tree", None)
        EVENTS.publish(["tree"])
        r["view"] = cmanifest.view(name)
        return h._send(200, json.dumps(r, ensure_ascii=False, default=str))
    except Exception as e:
        return h._send(500, f"error: {type(e).__name__}", "text/plain")


def _post_agent_write(h, call):                         # a manifest-creating POST: the core's `new`/`adopt` (commit by itself); 400 its words, 409 a held lock
    try:
        b = _body(h, 12000)
        name = str(b.get("name") or "")
        if not cmanifest.valid_name(name):
            return h._send(400, json.dumps({"error": "неверное имя агента"}, ensure_ascii=False))
        actions._ensure_path()
        try:
            r = call(name, b)
        except cmanifest.Busy as e:
            return h._send(409, json.dumps({"error": str(e)}, ensure_ascii=False))
        except ValueError as e:
            return h._send(400, json.dumps({"error": str(e)}, ensure_ascii=False))
        finally:
            _cache.pop(("agent-view", name), None)
            _cache.pop(("cfg", name), None)
        _cache.pop("tree", None)
        EVENTS.publish(["tree"])
        r["view"] = cmanifest.view(name)
        return h._send(200, json.dumps(r, ensure_ascii=False, default=str))
    except Exception as e:
        return h._send(500, f"error: {type(e).__name__}", "text/plain")


def post_agent_adopt(h):                               # «завести агента»: a manifest for a flat role
    return _post_agent_write(h, lambda name, b: cmanifest.adopt(name))


def post_agent_create(h):                              # the new-agent form: the wizard's core (/api/agent/new stays the session builder)
    return _post_agent_write(h, cmanifest.create)


def post_action(h):
    try:
        b = _body(h, 12000)
        try:
            model = str(b.get("model") or "")
            changes = b.get("changes")                       # {key: value} of the session configuration form (action `config`)
            force = b.get("force", False)
            if not isinstance(force, bool):
                raise ValueError("force: true или false")
            it = remote_item(str(b.get("name")))
            if it:                                           # remote agent: only the operator's configured `actions`, else read-only
                r = actions.run_remote(str(b.get("action")), it, (POLL.nodes if POLL else {}).get(it["node"]), str(b.get("provider") or ""), b.get("dry") is not False, DB, model=model, changes=changes, force=force)
                _cache.pop("tree", None)
                if b.get("dry") is False:
                    EVENTS.publish(["tree"])
                return h._send(200, json.dumps(r, ensure_ascii=False))
            items = [i for g in cached("tree", 2, build_tree)["groups"] for i in g["items"]]
            names = {i["name"] for i in items}
            to = str(b.get("to") or "")
            adapters.check_action(str(b.get("name")), next((i for i in items if i["name"] == b.get("name")), None), str(b.get("action")),
                                  str(b.get("provider") or ""), model, changes, force)   # mcode / codex / opencode: up, restart, close only
            live_names = set(sess_index()) | {i["name"] for i in items if i.get("launcher") in adapters.NAMES and i.get("live") is not False}
            args = (str(b.get("action")), str(b.get("name")), str(b.get("provider") or ""), b.get("dry") is not False, names, DB, live_names)
            if not args[3] and args[0] in LONG_ACTIONS:
                actions.build(args[0], args[1], args[2], False, args[4], model, changes, force, to)      # a bad request is a 400 now, not a failed job
                try:
                    actions.claim(args[1], args[0])                  # a double click: the second identical request is a 409
                except actions.AlreadyRunning as e:
                    return h._send(409, json.dumps({"error": str(e)}, ensure_ascii=False))

                def job_run():
                    try:
                        return actions.run(*args, model=model, changes=changes, force=force, to=to)
                    finally:
                        actions.release(args[1], args[0])
                try:
                    jid = start_job(job_run)
                except BaseException:
                    actions.release(args[1], args[0])
                    raise
                _cache.pop("tree", None)
                return h._send(200, json.dumps({"job": jid}, ensure_ascii=False))
            if not args[3]:
                try:
                    actions.claim(args[1], args[0])
                except actions.AlreadyRunning as e:
                    return h._send(409, json.dumps({"error": str(e)}, ensure_ascii=False))
            try:
                r = actions.run(*args, model=model, changes=changes, force=force, to=to)
            finally:
                if not args[3]:
                    actions.release(args[1], args[0])
            _cache.pop("tree", None)
            _cache.pop(("cfg", str(b.get("name"))), None)
            if b.get("dry") is False:
                EVENTS.publish(["tree"])
        except ValueError as e:
            return h._send(400, json.dumps({"error": str(e)}, ensure_ascii=False))
        return h._send(200, json.dumps(r, ensure_ascii=False))
    except subprocess.TimeoutExpired:
        return h._send(504, json.dumps({"error": "команда не завершилась за 2 минуты"}, ensure_ascii=False))
    except Exception as e:
        return h._send(500, f"error: {type(e).__name__}", "text/plain")


def post_layouts(h):
    try:
        body = _body(h, 100_000)

        def valid(v):
            if isinstance(v, list):
                return len(v) <= 12 and all(isinstance(x, str) for x in v)
            return isinstance(v, dict) and isinstance(v.get("scheme"), str) and valid(v.get("slots"))
        ok = isinstance(body, dict) and len(body) <= 50 and all(isinstance(k, str) and valid(v) for k, v in body.items())
        if not ok:
            return h._send(400, "bad layouts", "text/plain")
        write_layouts(body)
        EVENTS.publish(["layouts"])
        return h._send(200, "{}")
    except Exception as e:
        return h._send(500, f"error: {type(e).__name__}", "text/plain")


def post_open(h):                                      # открыть http(s)-ссылку из панели: команда открытия (config link.open; по умолчанию xdg-open)
    try:
        b = _body(h, 8000)
    except ValueError:
        return h._send(400, json.dumps({"ok": False, "error": "не JSON"}, ensure_ascii=False))
    r = openlink.open_url(b.get("url") if isinstance(b, dict) else None)
    return h._send(200 if r.get("ok") else 400, json.dumps(r, ensure_ascii=False))


POST_ROUTES = {
    "/api/open": post_open,
    "/api/session-mode": post_session_mode,
    "/api/ask/answer": post_ask_answer,
    "/api/groups": post_groups,
    "/api/agent/new": post_agent_new,
    "/api/agent/set": post_agent_set,
    "/api/agent/adopt": post_agent_adopt,
    "/api/agent/create": post_agent_create,
    "/api/action": post_action,
    "/api/layouts": post_layouts,
}


class H(BaseHTTPRequestHandler):
    def _send(self, code, body, ctype="application/json; charset=utf-8"):
        b = body if isinstance(body, bytes) else body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(b)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(b)

    def _events(self):
        """SSE-поток изменений: text/event-stream, события `change` {"topics": [...], "ts": ...}; комментарий-пинг
        раз в HEARTBEAT_S держит соединение живым через nginx (proxy_read_timeout 60 с); X-Accel-Buffering: no —
        прокси не копит поток. Соединение держится, пока клиент не отвалится (ошибка записи)."""
        q = EVENTS.subscribe()
        try:
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("X-Accel-Buffering", "no")
            self.end_headers()
            self.wfile.write(b"retry: 2000\n\n")
            self.wfile.flush()
            while True:
                try:
                    msg = q.get(timeout=cevents.HEARTBEAT_S)
                except queue.Empty:
                    self.wfile.write(b": ping\n\n")
                    self.wfile.flush()
                    continue
                self.wfile.write(b"event: change\ndata: " + json.dumps(msg, ensure_ascii=False).encode("utf-8") + b"\n\n")
                self.wfile.flush()
        except OSError:
            pass
        finally:
            EVENTS.unsubscribe(q)

    def do_GET(self):
        host = (self.headers.get("Host") or "").split(":")[0]
        if host not in HOSTS:
            return self._send(403, "host not allowed", "text/plain")
        path, _, qs = self.path.partition("?")
        q = dict(x.split("=", 1) for x in qs.split("&") if "=" in x)
        try:
            if not path.startswith("/api/"):                 # страница и её модули — каталог web/
                f = os.path.realpath(os.path.join(WEB, "index.html" if path == "/" else path.lstrip("/")))
                if f.startswith(WEB + os.sep) and os.path.isfile(f):
                    return self._send(200, open(f, "rb").read(), MIME.get(os.path.splitext(f)[1], "application/octet-stream"))
            route = GET_ROUTES.get(path)
            if route:
                return route(self, q)
        except Exception as e:                           # сервер не падает от одного запроса
            return self._send(500, f"error: {type(e).__name__}", "text/plain")
        self._send(404, "not found", "text/plain")

    def do_POST(self):
        host = (self.headers.get("Host") or "").split(":")[0]
        origin = self.headers.get("Origin") or ""
        if host not in HOSTS or (origin and re.sub(r"^https?://", "", origin).split(":")[0] not in HOSTS):
            return self._send(403, "not allowed", "text/plain")
        route = POST_ROUTES.get(self.path)
        if route:
            return route(self)
        return self._send(404, "not found", "text/plain")

    def log_message(self, *a):
        pass


if __name__ == "__main__":
    DB = store.connect()
    registry.init(DB)
    POLL = cnodes.Poller(cnodes.load_config(), path=cnodes.config_path())
    POLL.start()
    cdeepseek.init(DB)
    WATCH = cevents.Watcher(probe, EVENTS, on_change=on_change)
    WATCH.start()

    def _ds_loop():                                        # замер баланса раз в 10 минут, пока панель жива (без ключа — ничего)
        while True:
            try:
                cdeepseek.sample(DB)
            except Exception:
                pass
            time.sleep(cdeepseek.EVERY)
    threading.Thread(target=_ds_loop, daemon=True).start()
    ThreadingHTTPServer(("127.0.0.1", PORT), H).serve_forever()
