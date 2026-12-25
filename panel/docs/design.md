# Единая панель — устройство (14.12.2026)

Замысел: одна единая панель — сессии, графики, расходы, вся информация по каждому агенту; стек и архитектура сразу такие, чтобы их можно было нормально поддерживать.

## Что это («панель управления процессами агентов»)
Только про работу с агентами на этой машине: видеть, понимать, **управлять**. Общение с коллегами — Mattermost (ai-most), сюда не входит;
панель лишь показывает ящик и «кто кого ждёт». Управление — те же команды, что у человека, а не своя логика:

| Кнопка | Команда под ней | Защита |
| ---- | ---- | ---- |
| Поднять | `aia up <имя>` (рецепт) | подтверждение, показ команды (`--dry`) |
| Перезапустить | `aia restart run <имя>` (`aia restart ask` → простой → «да» сессии) | только в простое, `--force` недоступен из страницы |
| Сжать | `aia idle` / `/self-compact` | подтверждение |
| Закрыть | `aia close <имя>` | двойное подтверждение, у ✋ и 🔨 — отказ |
| Провайдер | `aia restart run <имя> --provider …` | не для лаунчеров из `protected_launcher_prefixes` (по умолчанию пусто) |

Сервер запускает только команды из белого списка, имя — из известных сессий, журнал действий `actions.log` (время, кто, команда; без секретов).
Нет логики «кого поднимать» в странице: источник — `aia` и рецепты сессий, панель — его кнопка.

## Группы — только интерфейс
В tmux — одна сессия `agents`, агент = окно. Категории (bots, infra, …) — метки в файле панели `~/.local/state/agents-web/groups.json`
(роль → группа), не сессии мультиплексора. «Перенести в группу» = смена метки, без перезапуска. Метка группы не влияет на `aia up` и перезапуск.

## Правила (чтобы не превратилось в гору)
1. **Один сервис, один адрес** `http://agents.localhost/`; разделы — внутри страницы, не отдельные сайты. `ttyd` — внутренняя деталь за `/term/`.
2. **Без сборки**: нет npm, бандлеров, транспиляции. Правишь файл — F5. Поддержка не зависит от версии node.
3. **Зависимости — файлами в репо** (`web/vendor/`, с версией и sha256 в `vendor/README.md`): Preact + htm (интерфейс, ~15 КБ), uPlot (графики, ~50 КБ), xterm — внутри ttyd. Больше ничего без причины.
4. **URL = состояние**: `#/раздел/…`; раскладка слотов, открытый агент, период графика — в адресе.
5. **Данные только через сборщики** (`collectors/*.py`): один сборщик — один источник (сессии, расход, лимиты, внимание, ящик). Страница ходит только в `/api/<имя>`, ничего не читает сама.

## Устройство
```
agents-web/
  server.py            таблицы маршрутов GET_ROUTES / POST_ROUTES, проверка Host/Origin; логики данных нет
  collectors/          agent.py attention.py actions.py …; tree.py (дерево агентов, чтение процессов и журналов), cache.py (кэш с ttl), jobs.py (долгие действия)
  store.py             SQLite ~/.local/state/agents-web/panel.db — история машины; расход и пробуждения не свои: aia dashboard
  web/
    index.html         каркас: боковая навигация + <main>
    app.js             роутер по #/…, общий опрос, состояние
    views/             sessions.js agent.js usage.js attention.js  (по файлу на раздел)
    ui/                общие кирпичи: dot.js status.js chart.js (обёртка uPlot) term.js (iframe ttyd)
    vendor/            preact, htm, uplot
  tmux-view            вид окна tmux для ttyd
  tests/               unittest на каждый сборщик (на записанных образцах) + pty-проба страницы
```

## Разделы
| Раздел | Что внутри | Источник |
| ---- | ---- | ---- |
| Внимание (главная) | ✋ сессии, непрочитанное, уведомления, тревоги argus | sessions, inbox, notif-log, argus |
| Сессии | дерево со статусами, слоты, живой терминал (tmux) | sessions, ttyd |
| Агент (`#/agent/<имя>`) | модель/провайдер, ctx %, когда разбудили, лента ящика (от кого, когда), график токенов, ход работы | журнал сессии, ящик, store |
| Конструктор (`#/builder`) | форма «Новый агент» (16.12.2026), см. ниже | `/api/roles`, `/api/agent/new` |
| Расходы | **готовый `aia dashboard`** в рамке (не дублируем): доля лимита, пробуждения, холодные перезаписи | iframe `usage.localhost` |

## Порядок работы (каждый шаг — рабочая страница, не заготовка)
1. Каркас: `web/` + роутер + перенос текущих «Сессий» без потери функций; сборщик `sessions`.
2. Терминал tmux в слоте (`ttyd`, фокус по наведению), `aia up` поднимает новые сессии в tmux.
3. Страница агента + `store` (ряды токенов/ctx).
4. Расходы и лимиты.
5. Внимание (главная).
Разделы про ПК («Машина», «Службы») убраны 14.12: панель — только про агентов.

## Поддержка
- Новый раздел = один сборщик + один view + один тест; больше нигде ничего не регистрируется (сервер и роутер находят по имени).
- Тесты: `python3 -m unittest discover tests`; страница — pty/headless-проба по чек-листу `docs/best-practices.md`.
- Любой урок после пробы — строкой в журнал уроков, в том же сеансе.

## Факт на 14.12 (что сделано)
Шаги 1–5 сделаны: каркас, терминал tmux в слоте, страница агента (через данные дашборда aia), «Внимание», кнопки «поднять/перезапустить».
Затем: группы-метки (`collectors/groups.py`), `aia up`, служба `tmux-agents` (чистое окружение).
Не сделано: лимиты провайдеров (нет источника), перенос живых агентов в tmux (по одному, по слову владельца), кнопки «перенести/сжать/закрыть», метки статуса и compact в tmux.
Урок: перед тем как строить раздел — искать, что уже есть (`aia dashboard` уже считал расход и пробуждения; свой сборщик пришлось снять).

## Remote agents (nodes) — read-only by default; terminal and restart/close when the operator configures them (15.12.2026, 16.12.2026)
Goal: see the agents of another machine (server, container) in the same list, without opening a port on it and without controls.
- **Node side.** `aia node tree --json` (`src/aia/node.py`): the tmux windows of this machine joined with the live session files and the
  transcript tail (last 64 KB per agent) -> `{node, ts, items[{name, mark, status, model, ctx, idle, unread, cwd, window, launcher}]}`. Status words are neutral
  (`working`, `waiting-you`, `idle`, `waiting-others`); the panel maps them to its labels. No arguments beyond `tree --json`, no writes, no
  message text, no env values; at most 200 items and 256 KB.
- **Panel side.** `collectors/nodes.py`: config `nodes.<name>.cmd` (argument list, no shell, stdin closed) + `interval` + optional `timeout`;
  a background thread per node runs it, hard timeout, output cap 512 KB, strict field-by-field validation; `Poller.snapshot()` is what
  `build_tree` reads (never a live call). A failure keeps the last good answer: the node shows "unavailable" (`down` on its cards) and the cards are "stale" once the last
  SUCCESS is older than 3 intervals; with no success yet there are no items. The tree gets `nodes: [{name, ok, stale, error, age, count}]` next to `groups`.
- **Cards.** Remote items are ordinary tree items with `remote: true`, `node`, `mux: "node:<name>"`, `remote_name`; the name is ALWAYS `name@node` (so
  `groups.AGENT` allows `@`; identity never depends on who else exists; local windows with `@` are ignored by `tmux_items`, so none hides a remote card). They have no `tsession`. `/api/action` never sends them to the local `aia` path: it refuses (400) unless the node has that action in its config (below);
  `/api/agent` returns `remote_card` (the tree fields only); `agent.js` shows a reduced card and does not ask `/api/role`.
- **Terminal and actions (16.12.2026).** Config `nodes.<name>.attach` (argv) and `nodes.<name>.actions.{restart,close}` (argv); `load_config` drops
  a template that is not a list of plain strings or has a `{...}` other than `{agent}`/`{window}`. `nodes.expand` substitutes inside arguments (never a shell),
  after matching the agent name against `AGENT` and the window against `^@[0-9]{1,9}$` (`parse` keeps the node's `window` only if it matches). Tree items carry
  `term` and `ops`, so the page shows a terminal / buttons only when configured. Terminal: the iframe loads `/term/?arg=node:<node>&arg=<agent>`; ttyd runs
  `tmux-view`, whose `node:` branch execs `panel/remote-attach`, which re-checks node (has `attach`) and agent (present in the panel's own `/api/tree`
  for that node; port from `AIA_PANEL_PORT`, default 8767) and execs the expanded argv — a forged URL cannot name an arbitrary command or agent.
  Actions: `actions.run_remote` — same two steps as local (dry shows the command, confirm runs it with a 120 s limit and writes the journal row
  `restart|close`, `name@node`, `node=<n>`, return code; output is not stored). The panel supplies no command of its own; what `restart` and `close` do is the operator's.
- **Not yet.** Spend and charts (the node will serve usage), compact/start/forget for remote agents, a long-lived connection instead of a poll per interval.
- **Debt.** `node.py` re-implements the reading that `server.py` does (`sess_index`, `tmux_items`, `ctx_pct`, `log_model`); the two should be folded
  onto `aia.node` once the format settles (TODO). The node's context % uses the engine's window rules (`claude.session_window`), and so does the panel (`collectors/agent.session_window`).

## MiniMax Code in the list (16.12.2026, step 1: read only)
`tmux_items` asks tmux for `#{pane_current_command}`; a window running `minimax-code` and not matched to a Claude session gets
`collectors/mcode.py` facts: model and context from the pane's bottom line, status and idle from the tail of the session journal
(see `CLAUDE.md`, "MiniMax Code"); the raw stopReason (or "нет сессии" when the window has no entry in the sessions map) is in `detail`, shown in the row tooltip. Pure functions over paths and text, cached per window for 2 s, never raising. The item carries
`launcher: "mcode"` (shown in the row tooltip) and is not a Claude agent: it is kept out of the registry (no ▶ after it closes), its Claude-only actions are hidden in the UI. Only the local active pane is recognised (remote nodes and non-active panes are not). Start/stop from the panel (`aia up`) is step 2.

## Session parameters in the agent card (16.12.2026)
`/api/agent` carries `params`, built by `collectors/params.py` from pure functions over what the server already reads: the process argv
(`procs.cmdline`), its environment merged with the `--settings` env (`procs.environ`, `params.settings_env`), the recipe (`recipe.read`),
the settings files (cached 5 s), the tree item (model, tmux session) and the pin/tiers/reminders (`params.extras_for`). The environment is
filtered by an allowlist of prefixes plus a deny rule on name segments that always wins; values are cut, JSON/token-like values masked,
the base URL reduced to its host. A stopped agent is rendered from the recipe's command line (same parser, no pid/environment);
a `mcode` window gets its own short group. The shape is rows in groups, so the UI knows no parameter by name — add a row in `build`.
No new endpoint, no subprocess per request.

## Конструктор — «Новый агент» (16.12.2026)
- Адрес = состояние формы: `#/builder?t=role|dir&r=<роль>&n=<имя>&d=<папка>`; правка адреса (в том числе «назад») сбрасывает показанную команду.
- Два вида: из роли (`aia tab open <роль> --session agents --name <имя> --new`; роли — `*.md` из `tab.agent_dirs`, первая папка побеждает, имя с `-` в начале пропускается) и в папке без роли (`aia tab open <имя> --session agents --cwd <папка> --new`).
- `GET /api/roles` — `[{name, description}]` (первая строка `description` из шапки, до 160 знаков). `POST /api/agent/new {kind, role, name, dir, provider, dry}` — dry по умолчанию; два шага как у `/api/action`: показ точной команды, затем выполнение с теми же параметрами; журнал — вид `new` (имя, `role=…` или `dir`; путь папки не пишется; таймаут — код 124); кэш дерева сбрасывается.
- Имя: `^[a-z0-9][a-z0-9-]{0,59}$` (так требует сам `aia tab open`), не занятое ни в дереве, ни в живых сессиях, ни в окнах tmux. Папка: существует, абсолютная (или с `~`); всё идёт списком аргументов, без оболочки.
- Новая папка: claude спрашивает «доверять ли папке», а `aia tab open` ждёт ответа около 40 с и возвращает ошибку, хотя вкладка открыта. Текст показа и ошибки напоминает: «проверьте вкладку»; код возврата в журнал пишется как есть.
- **Провайдер.** Выбор алиаса (`#/builder?…&p=`) уходит флагом `aia tab open … --provider <алиас>`: aia сам подставляет программу алиаса (`claude-go` и т. п.) вместо `claude` для этой новой сессии; рецепт появится при старте сессии, провайдер в нём — из окружения процесса (`AIA_LAUNCHER`), как при любом запуске через лаунчер. Неизвестный алиас отклоняется и панелью, и aia.
