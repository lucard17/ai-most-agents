# ai-most-agents — всё про агентов l17 (приватный, с 14.12.2026)

Движок сессий, панель «Workbench» в браузере и управление сессиями — одно место, логичное продолжение ai-most.

- `src/aia/` — движок: дом с `context.md`, `/self-compact`, `/wake-up`, перезапуск, вкладки tmux, дашборд расходов (`aia dashboard`); `aia up|close|provider|check` и `aia restart run --provider` — `sessions.py`, `providers.py` (алиасы провайдеров и защищённые префиксы — ключи конфига `providers`, `protected_launcher_prefixes`).
- `panel/` — панель `http://agents.localhost` только про агентов (Сессии, Внимание, Расходы): сервер, сборщики, `web/`, свои тесты и `CLAUDE.md`. Действия зовут `bin/aia` этого репозитория.
- `deploy/` — systemd и nginx панели. `contrib/systemd` — таймер idle.
- `skills/`, `hooks/` — команды и хуки плагина (плагин ставится из этой папки).

Как работаем (l17 14.12: «чтобы доработки летели пулей»): правка → тесты локально → коммит → push прямо в `main`. Без веток, PR, openspec и мутаций. CI (Ubuntu, около 2 минут) проверяет задним числом.
Требования — в README. Тесты: `PYTHONPATH=src python3 -m unittest discover -s tests -t tests` и `cd panel && python3 -m unittest discover tests`.
Только tmux (другие мультиплексоры убраны 14.12). Старая история и тяжёлая обвязка — в `ai-most-agents-old` (архив).
Не делать: `/self-restart` без слова l17; не печатать секреты.
