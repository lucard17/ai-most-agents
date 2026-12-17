# ai-most-agents

Долгие сессии Claude Code, которые переживают сжатие контекста, и панель **Workbench**: локальная веб-страница со всеми
агентами (окна tmux), живыми терминалами, категориями и расходами.

Две части в одном репозитории:

- **`aia`** — движок (`src/aia`, `bin/aia`) и плагин Claude Code (`skills/`, `hooks/`): дом работы с `context.md`,
  `/self-compact`, `/wake-up`, `/self-restart`, рецепты возврата, сжатие простаивающих, именованные сессии в tmux (`aia up`, `aia close`).
- **Workbench** (`panel/`) — панель в браузере над сессией tmux `agents`: дерево сессий, слоты с терминалами, карточка агента, расходы.

Только стандартная библиотека Python. Linux, только tmux.

## Требования

- `python3` 3.9+, `tmux`, CLI Claude Code (`claude`)
- `ttyd` — живые терминалы в панели (`sudo apt install ttyd` или релиз с https://github.com/tsl0922/ttyd/releases)
- `nginx` — **нужен для терминалов панели и раздела «Расходы»** (см. «Зачем nginx»); сама страница без него открывается
- пользовательские службы systemd (ими пользуется установщик)
- по желанию: мост ai-most для Mattermost (`aimost`) — только для кнопки «Сжать» и ящика в чате; без него панель так и скажет

## Установка

```bash
git clone https://github.com/lucard17/ai-most-agents && cd ai-most-agents

# 1. плагин (хуки и /команды для сессий Claude Code)
claude plugin marketplace add lucard17/ai-most-agents
claude plugin install ai-most-agents@ai-most-agents

# 2. движок в PATH и панель как пользовательские службы systemd
ln -sf "$PWD/bin/aia" ~/.local/bin/aia
deploy/install.sh --nginx ~/.config/ai-most-agents/nginx     # любая папка
```

`deploy/install.sh` проверяет `python3`, `tmux`, `ttyd`; подставляет путь этой копии (`@REPO@`) в шаблоны `deploy/systemd/*.service`
и кладёт их в `~/.config/systemd/user`; включает и запускает `tmux-agents` (сессия tmux `agents`), `ttyd-agents` (терминалы,
127.0.0.1:7682), `agents-web` (панель, 127.0.0.1:8767) и `aia-dashboard` (расходы, 127.0.0.1:8765). Повторный запуск безопасен —
делайте его после `git pull`. Флаги: `--nginx <папка>` (записать туда файлы сайтов), `--no-start`.
Снять всё: `deploy/uninstall.sh` (`--keep-tmux` оставляет сервер tmux, а с ним и работающих агентов).

### Зачем nginx

Страница берёт терминалы по адресу `/term/` и расходы с `http://usage.localhost/` того же происхождения. Оба проксирует nginx
(`deploy/nginx/agents-web.conf`, `usage.conf`; сайты `agents.localhost` и `usage.localhost`, только с этой машины). Без nginx на
http://127.0.0.1:8767 видны дерево, карточки и категории, но слоты с терминалами пусты, а «Расходы» не показываются. Встроенного
прокси нет. После `--nginx <папка>`: добавьте `include <папка>/*.conf;` в `http {}`, `sudo nginx -t && sudo nginx -s reload`
и откройте http://agents.localhost (браузеры сами ведут `*.localhost` на 127.0.0.1).

## Первые шаги

```bash
aia up my-agent          # именованная сессия в tmux (окно «my-agent» в сессии «agents»)
aia check                # сессии, поднятые вокруг своей обёртки (код 1, если есть)
```

Откройте http://agents.localhost (или http://127.0.0.1:8767 без nginx), раздел **Сессии**:

- слева категории с агентами и статусами; перетащите агента на слот — в нём откроется его терминал;
- в слоте несколько **вкладок**: агентов тащат на слот или вкладку, вкладки — между слотами; 📌 не даёт заменить вкладку;
- категории — свободные метки (`+ новая категория`, перетащить агента на заголовок), процессы они не трогают;
- ⓘ открывает карточку: контекст с отметками сжатий, расход по дням, ящик; действия (поднять, перезапустить, сжать контекст, закрыть — в карточке и в меню агента) сперва показывают пробный прогон;
- адрес страницы — её состояние (раскладка, слоты, вкладки, карточка): его можно скопировать, обновить, вернуться «назад».

Все команды движка: `aia --help`.

Персональные настройки сессии — пороги сжатия, окно контекста, пинг сжатия по простою (режим, пороги, период) —
хранятся в рецепте сессии и меняются через `/session-config`; см. [`docs/session-settings.md`](docs/session-settings.md).
Как собирается запуск из слоёв: [`docs/launch-builder.md`](docs/launch-builder.md). Рецепты возврата, перезапуски,
`self-restart`, `up/close`, `tab`: [`docs/recipes-and-restart.md`](docs/recipes-and-restart.md). Сжатие по простою и
самосжатие: [`docs/idle-compaction.md`](docs/idle-compaction.md). Дом работы и хуки:
[`docs/hooks-and-work-home.md`](docs/hooks-and-work-home.md). Расход и статистика:
[`docs/usage-and-spend.md`](docs/usage-and-spend.md). Удалённые узлы и панель:
[`docs/node-and-panel.md`](docs/node-and-panel.md). Все документы-каноны: [`docs/README.md`](docs/README.md).

## Настройка

Файл пользователя `~/.config/ai-most-agents/config.json` (или `$AIA_CONFIG_HOME/config.json`); файл проекта
`<проект>/.claude/ai-most-agents.json` сильнее. Умолчания — в `src/aia/config.py`.

```json
{
  "providers": {"go": "claude-go", "local": "claude-local"},
  "protected_launcher_prefixes": ["claude-bot-"],
  "close": {"wrapper_markers": ["my-wrapper"]}
}
```

- `providers` — алиасы для `aia up <имя> --provider <алиас>`, `aia restart run <имя> --provider <алиас>` (и выбора в панели):
  алиас -> программа-лаунчер. Встроен только `claude` -> `claude`; ваши записи добавляются.
- `protected_launcher_prefixes` — сессия, чей лаунчер в рецепте начинается с такого префикса, отказывается менять провайдера
  (обёртка несёт личность, например git-учётку, а другой лаунчер её потеряет). По умолчанию пусто.
- `close.wrapper_markers` — подстроки командных строк обёрток, которые `aia close` останавливает вместе с `claude`.
- `AIA_PANEL_USER` (окружение `agents-web`) — имя отправителя для кнопки «Сжать» (по умолчанию `user`).

## Безопасность

- Всё слушает только 127.0.0.1: панель 8767, ttyd 7682, дашборд 8765. Сайты nginx пускают только с этой машины.
- Панель отвечает только на Host `agents.localhost`, `localhost`, `127.0.0.1` и проверяет `Origin` у каждого POST (DNS rebinding, чужие формы).
- Действия — белый список (`up`, `restart`, `compact`, `close`, `forget`), имя должно быть известным агентом, провайдер — ключом конфига; каждое действие пишется в журнал панели; команды запускаются без оболочки.
- **ttyd запущен на запись (`-W`) и без пароля: любой, кто достанет до 127.0.0.1:7682, печатает в ваши сессии с вашими правами.** Держите панель на машине, где вход только у вас; эти порты не пробрасывайте.
- Секреты в `config.json` не кладите — панели они не нужны.

## Направление

Сегодня агенты — окна tmux на этой машине. Агенты в контейнерах и на других серверах — планируемое направление; панель этого пока не умеет.

## Если не работает

- **«host not allowed» / 403** — открыли по другому имени или IP. Нужны `agents.localhost`, `localhost` или `127.0.0.1`.
- **Слот пуст или «соединение закрыто»** — нет сайта nginx (см. «Зачем nginx») или упал `ttyd-agents`:
  `systemctl --user status ttyd-agents`, `journalctl --user -u ttyd-agents -n 30`.
- **«Расходы» пусто** — `systemctl --user status aia-dashboard` и сайт `usage.localhost` (`--nginx`).
- **`tmux-agents` падает с «duplicate session»** — сессию `agents` уже завели руками; `install.sh` тогда включает службу, но не запускает. Остановите тот tmux или продолжайте им пользоваться.
- **`aia up` пишет «provider is unknown»** — добавьте алиас в `providers` конфига.
- Поменяли шаблоны юнитов — запустите `deploy/install.sh` ещё раз.

## Где лежит состояние

- `~/.local/state/agents-web/` — база панели `panel.db` (журнал действий, раскладки, порядок) и `groups.json` (категории)
- `~/.local/state/ai-most-agents/` (или `$AIA_DATA_DIR`) — рецепты именованных сессий, закрепления дома
- `~/.config/ai-most-agents/config.json` — настройка
- `~/.config/systemd/user/{tmux-agents,ttyd-agents,agents-web,aia-dashboard}.service` — собранные юниты
- `~/.claude/sessions`, `~/.claude/projects` — файлы самого Claude Code, только чтение

## Тесты

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -t tests
cd panel && python3 -m unittest discover tests
```

MIT, см. `LICENSE`. Рабочие заметки для разработчиков: `CLAUDE.md`, `panel/CLAUDE.md`.
