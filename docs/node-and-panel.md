# Remote nodes and the Workbench panel — behaviour canon

The Workbench panel (`panel/`, `http://agents.localhost`) is a local read-and-control page over the tmux session's
agents. It can also show the agents of other machines (nodes) by polling `aia node tree --json` on them. This file is
the source of rules; `Test:` names the test that keeps each rule.

## The node side — `aia node tree --json`

On the node, the command takes **no other arguments** (`usage` + exit 2 otherwise) and writes nothing. It reads the
node's tmux windows, the live Claude session files and the tail of each transcript, and prints one JSON object on
stdout:

```json
{"node": "<name>", "ts": 1730000000,
 "items": [{"name": "…", "mark": "…", "status": "working|waiting-you|idle|waiting-others|unknown",
            "model": "…", "ctx": 42, "idle": 60, "unread": 0, "cwd": "…", "window": "@12", "launcher": "…"}]}
```

- Items come from the tmux windows (sessions `view-*` are browser views, not agents). The window name may start with
  the hook's mark emoji (`🔨` working, `✋` waiting-you, `💤` idle, `⏳` waiting-others); without a mark the status
  comes from the session file, and a `shell` status older than `SHELL_STALE` (600 s) is a forgotten background shell
  and counts as idle, not working. Names with characters outside `[A-Za-z0-9._-]{1,60}`, shells (`bash`, `sh`, …) and
  duplicates are skipped; a window without a live process has no session fields.
- `ctx` is the context percent of the last answer (window via `claude.session_window`), `idle` seconds since the
  session's last status update, `unread` the ai-most inbox count, `cwd`, `window` (tmux window id matching `@[0-9]{1,9}`,
  else empty; the panel accepts `@[0-9]{1,6}` and blanks a longer one), `launcher` (`AIA_LAUNCHER`, truncated). At most `MAX_ITEMS` 200 items and `MAX_BYTES` 256 KB (the item list is
  halved from the end until the output fits — `MAX_BYTES` counts UTF-8 bytes; see `tests/test_node.py`).
- Never message text, environment values or keys — only the listed fields (transcript tail is 64 KB).
  `Test: tests/test_node.py::NodeTree::test_item_fields_from_tmux_session_and_transcript`, `tests/test_node.py::NodeTree::test_session_of_a_provider_config_dir_is_found`,
  `tests/test_node.py::NodeTree::test_output_never_carries_message_text_or_environment_values`,
  `tests/test_node.py::NodeTree::test_bad_names_and_duplicates_are_skipped`,
  `tests/test_node.py::NodeTree::test_item_count_and_size_are_capped`,
  `tests/test_node.py::NodeTree::test_cli_prints_json_and_refuses_other_arguments`.
- `AIA_NODE_NAME` sets the node name (else the host name, sanitized to `[A-Za-z0-9._-]`, up to 40 chars);
  `AIA_TMUX`, `AIA_SESSIONS` (otherwise the `sessions/` of every Claude config dir, provider dirs included), `AIA_INBOX`, `AIA_PROJECTS`, `AIA_PROC` override the paths for odd layouts and tests.
- `aia node read <path>` — one text document of this node for the panel's file viewer: the same JSON the panel's
  `/api/doc` answers (`{path, name, size, mtime, content}` or `{error, …}`). Only a regular text file whose real path is
  inside the node user's home (a symlink out is refused), absolute or `~/…`; binaries (a NUL byte) and files over 2 MB are
  refused with their name and size; secret files are refused before reading (a `key` file under `~/.config/providers/*/`,
  `.env`/`*.env`, `.netrc`, `credentials*`, anything under `~/.ssh/`, `~/.gnupg/`, `~/.config/aimost/bots/`, and
  owner-only (no group/other bits) files whose name has key/token/secret). Exactly one argument; anything else — usage and
  exit 2. `Test: tests/test_node.py::NodeRead::test_reads_a_text_file_under_home_with_meta_and_cyrillic`,
  `tests/test_node.py::NodeRead::test_only_files_under_home_are_read`,
  `tests/test_node.py::NodeRead::test_secret_files_are_refused_unread`,
  `tests/test_node.py::NodeRead::test_binary_and_oversize_are_refused_with_meta`,
  `tests/test_node.py::NodeRead::test_cli_read_prints_json`.

## The panel side — polling

Configured in `~/.config/ai-most-agents/config.json` (or `$AIA_CONFIG_HOME/config.json`), key `nodes`:

```json
{"nodes": {"host-a": {"cmd": ["ssh", "-o", "BatchMode=yes", "host-a", "aia", "node", "tree", "--json"], "interval": 15,
                      "doc": ["ssh", "-o", "BatchMode=yes", "host-a", "aia", "node", "read", "{path}"]}}}
```

`doc` is optional and off unless written: an argument list like `cmd` (no shell) whose only placeholder is `{path}`
(an absolute path on that node; validated — no `..`, no control characters) that prints the same JSON as `/api/doc`. A
node without `doc` keeps its files unread by the panel (the overlay shows «у узла … не задана команда doc»). The reply
is checked field by field — `path`, `name`, `size`, `mtime`, `content` (a text ≤ 2 MB, no NUL byte) or `error`; nothing
else of it is passed on. `Test: panel/tests/test_nodes.py::Config::test_the_doc_command_is_read_and_takes_only_the_path_placeholder`,
`panel/tests/test_nodes.py::RemoteConfig::test_expand_doc_substitutes_only_the_path_as_one_argument`,
`panel/tests/test_doc.py::Remote::test_the_nodes_doc_command_returns_the_text_and_fields_are_checked`,
`panel/tests/test_doc.py::Remote::test_a_bad_reply_a_failed_command_a_missing_doc_and_a_relative_path_are_errors`,
`panel/tests/test_doc.py::Remote::test_an_oversize_or_binary_reply_is_refused`,
`panel/tests/test_doc.py::Api::test_get_api_doc_with_node_asks_the_nodes_doc_command`.

- `cmd` is an argument list run without a shell, stdin closed; the panel adds nothing to it. `interval` — seconds
  between polls (clamped 5–3600, default 15); optional `timeout` — hard limit of one poll (clamped 2–30, default
  `min(10, interval)`). Bad entries are dropped: a bad node wholly, a bad `attach`/action alone (the node stays with
  less). `Test: panel/tests/test_nodes.py::Config`.
- The config file is watched (every 5 s): a node added, changed or removed there takes effect without a restart of the
  panel; a missing or half-written file changes nothing. The first polls start 0.3 s apart, so that many nodes on one
  host do not open their ssh at the same moment. `Test: panel/tests/test_nodes.py::Reload`.
- Polling runs in the background (one thread per node); `/api/tree` reads only the last answer, so a dead node never
  slows the page. A failed command, a timeout (hard), output over 512 KB or an answer that is not the expected JSON
  makes the node "unavailable": the last good answer stays on screen, marked down; once it is older than 3 intervals
  the cards are marked "stale"; a node that never answered has no cards. Fields are sanitized; item count capped at
  200. `Test: panel/tests/test_nodes.py::Poll::test_timeout_is_hard`,
  `panel/tests/test_nodes.py::Poll::test_stale_after_three_intervals_and_recovery`,
  `panel/tests/test_nodes.py::Poll::test_failure_after_success_keeps_the_last_answer_and_marks_it`.

## Remote agents in the tree

- A remote agent is always named `name@node` (list, address `&a=`, categories, slots, saved layouts); local tmux
  windows with `@` in the name are ignored for that reason. A local window named like a remote agent does not hide it.
  `Test: panel/tests/test_nodes.py::Merge::test_remote_name_is_always_name_at_node`,
  `panel/tests/test_nodes.py::Tree::test_local_window_named_like_a_remote_agent_does_not_hide_it`.
- Remote cards carry only what the node's answer holds — no usage, no process data, no params. Remote agents are not
  registered as known local agents, so local actions refuse them; a broken node does not break the tree.
  `Test: panel/tests/test_nodes.py::Merge::test_remote_card_has_no_usage_or_process_data`,
  `panel/tests/test_nodes.py::Tree::test_remote_agents_are_not_registered_as_known_local_ones`,
  `panel/tests/test_nodes.py::Tree::test_broken_node_does_not_break_the_tree`.

### Terminal and control (optional, off unless configured)

A node may also have `attach` — a command that opens the agent's tmux window on that node — and `actions` with
`restart` and/or `close`. All are argument lists like `cmd`: no shell, and the panel invents no command of its own.
The only substitution is `{agent}` (the agent's name on the node) and `{window}` (its tmux window id from the node's
own answer), replaced inside the arguments; a name or window id that does not match its pattern, or an agent not in
the node's current answer, is refused. A node without `attach` shows no terminal, without `actions` no buttons —
read-only behaviour. Restart and close ask first (the panel shows the command, you confirm), run the configured argv
and are written to the action journal.
`Test: panel/tests/test_nodes.py::RemoteConfig::test_expand_substitutes_only_inside_arguments_without_a_shell`,
`panel/tests/test_nodes.py::RemoteConfig::test_expand_refuses_bad_values`,
`panel/tests/test_nodes.py::RemoteConfig::test_no_attach_or_actions_means_read_only`,
`panel/tests/test_nodes.py::RemoteActions::test_dry_shows_the_command_and_runs_nothing`,
`panel/tests/test_nodes.py::RemoteActions::test_confirm_runs_the_argv_and_journals`.
Security: use `ssh -o BatchMode=yes` with a key that can run only that command (`command="…"` in
`authorized_keys`); keep passwords and keys out of the config; the reply is validated field by field before it is shown.

## The local panel

- `panel/server.py` on `127.0.0.1:8767`; answered only for Host `agents.localhost`, `localhost`, `127.0.0.1`; `Origin`
  is checked on every POST (DNS rebinding, cross-site forms). Data logic lives in `panel/collectors/` (one collector
  per source: `agent`, `attention`, `actions`, `groups`, `nodes`, `mcode`, `params`, `window`, `deepseek`, `models`);
  `panel/store.py` is the panel's SQLite database (`~/.local/state/agents-web/panel.db`: action journal, layouts,
  order, DeepSeek balance samples; the journal keeps the last 2000 rows, balance samples 14 days; an old `groups.json` is
  migrated into the database once and renamed `.migrated`).
- The page is a no-build app (`panel/web/`: `index.html`, `app.js`, `views/*.js`, shared `ui/`, vendored preact, htm,
  uplot); the URL is the page state (`#/раздел?…` — layout, slots, tabs, card `&a=`, etc.).
- **Reactivity — SSE push instead of polling** (`panel/collectors/events.py`, `panel/server.py`, `panel/web/ui/kit.js`):
  the page keeps one `EventSource('/api/events')`; `GET /api/events` answers `text/event-stream` (`retry: 2000`,
  `X-Accel-Buffering: no`, a `: ping` comment every `HEARTBEAT_S` 15 s so nginx `proxy_read_timeout` 60 s does not cut
  it) and sends `event: change` with `data: {"topics": [...], "ts": ...}`. Topics: `tree` (tree, agents, agent card,
  attention), `limits`, `usage` (spend), `mode` (inbox global mode), `layouts`. The watcher (`events.Watcher`,
  thread `panel-watch`) runs only while at least one SSE subscriber exists: every `WATCH_S` 1 s it calls `probe()` — a
  fresh tree signature without ticking fields (`ts`, `idle`, `age`) plus the notif-log stat for `tree`, the limits
  snapshot without `at` for `limits` (at most every 5 s), the usage DB and limits-history stat for `usage`, the
  `.global-mode` stat for `mode`; a changed signature drops the caches of the affected topic (`on_change`) and
  publishes. Mutations publish directly: POST `/api/groups`, `/api/agent/new` (dry false), `/api/action` (dry false,
  local and remote), `/api/session-mode` (`mode`, `tree`), `/api/layouts` (`layouts`), and a finished long job
  (`start_job` → `tree`). The page maps an API URL to topics (`topicsFor` in `kit.js`: `/api/tree|agents|agent|groups`
  → `tree`; `/api/attention` → `tree`, `limits`; `/api/limits` → `limits`; `/api/session-mode` → `mode`; `/api/layouts`
  → `layouts`; `/api/role|deepseek|models|usage*` → `usage`, `limits`) and `usePoll` refetches on a matching event;
  `post()` and `finish()` (a finished long job) bump the topics locally at once (optimistic refresh) and the server
  event confirms. Polling stays the fallback: the old interval `ms` runs while the stream is closed or unsupported, a
  rare `max(ms, 30 s)` while it is open; `document.hidden` still skips the network.
  `Test: panel/tests/test_events.py` (Bus, Watcher, `/api/events` stream and unsubscribe, POST publish, `on_change`,
  the tree signature), `panel/tests/test_web_static.py::Static::test_the_page_reacts_to_sse_events_and_keeps_polling_as_fallback`.
- **UI system** (`panel/web/style.css`, shared bricks in `panel/web/ui/kit.js`): one `:root` token block holds the
  colours (`--bg`, `--side`, `--line`, `--line-strong`, `--fg`, `--dim`, `--hover`, `--hover-strong`, `--accent`,
  `--accent-strong`, `--sel`, `--sel-border`, `--link`, statuses `--ok`/`--warn`/`--bad`/`--status-*`), spacing
  `--sp-1…8`, radii `--r-0`/`--r-sm`/`--r-pill`, font sizes and families `--fs-*`/`--font-*`, and the control heights
  `--ctl-h`/`--ctl-h-sm`; CSS rules use `var(--…)` and old hard-coded colours live only in that block. Shared
  component classes: text button `.btn` (`.btn.inline`, `.btn.danger`), square icon button `.ibtn`/`.icon-btn` of
  `var(--ctl-h)`, chip `.chip` (with `.sc`, `.gm-v`), badge `.badge` (with `.lp`, `.mx`, `.bd`, `.ub`, `.tag`), card
  `.card`, input `.field`, menu item `.menu-it`; the card header's action icons are `.ibtn`. The slot header's `+`
  and `ⓘ` are one `.k` square icon-button class of `var(--ctl-h)` (`.ph .k`; `.ph .k.add`/`.ph .k.info` only set
  `flex:0 0 auto`, active `.on`), and the empty slot's `+` is the same `.panel.empty .k.add`. Every section
  (`views/sessions.js`, `usage.js`, `agent.js`, `builder.js`, `attention.js`, `config.js`) and shared `ui/*.js` use
  these classes; behaviour stays in the views.
  `Test: panel/tests/test_web_static.py::Static::test_ui_system_tokens_live_in_the_root_and_rules_use_them`,
  `panel/tests/test_web_static.py::Static::test_ui_kit_components_are_shared_classes_and_all_sections_use_them`,
  `panel/tests/test_web_static.py::Static::test_the_slot_add_and_info_buttons_share_one_icon_button_class_and_height`.
- Page state in **Сессии** is the address (no copy in the page): the search text `q=` (urlencoded), the active slot `as=` (omitted for the first), the period of the agent cards `d=` (1, 3, 7, 14; omitted for 3; one per page, as in «Расходы»); `q` and `as` are written without a history entry, every layout write keeps them (`panel/web/views/sessions/state.js`). `Test: panel/tests/test_web_static.py::Static::test_search_active_slot_and_card_period_are_in_the_address`.
- Slot layout schemes in **Сессии** (`panel/web/views/sessions.js`, `SCHEMES`; the scheme key is the address `s=`):
  `1`, `2h`, `2v`, `3h`, `3v` (three slots stacked vertically, one column), `4`, `6`, `1+2`, `1+3`, `2+1`; each
  entry is `{n, t, a, l}` — slot capacity, `grid-template-areas`, the area of every slot, the `#schemes` button
  label. The scheme buttons (`#schemes`) sit inside the collapsible «Раскладки» block (`#lay`) above the saved
  layouts. A scheme is chosen by its button; a saved layout keeps `{scheme, slots}`; split fractions live in
  `localStorage['ui.fr.<scheme>']`; an unknown `s=` falls back to `2h`, a saved layout with an unknown scheme to `4`.
  `Test: panel/tests/test_web_static.py::Static::test_three_vertical_slots_scheme`.
- **Slot tab strip** (`panel/web/views/sessions.js`, `style.css`): the tabs of a slot sit in one horizontally scrollable
  `.ph .tabs` strip (`overflow-x:scroll`, thin 6px scrollbar with a transparent track); a tab keeps its own width
  (`flex:0 0 auto; max-width:100%`)
  instead of shrinking, so the strip overflows and scrolls. A vertical mouse wheel over the strip scrolls it sideways
  (`wheelTabs`). The active tab is always visible: on a tab switch, active-slot change, tab-list
  change or strip resize the strip scrolls to bring `.tab.on` into view (`scrollActiveTabIntoView`).
  `Test: panel/tests/test_web_static.py::Static::test_the_tab_strip_scrolls_and_keeps_the_active_tab_visible`.
- **Add agent to a slot** (`panel/web/views/sessions.js`, `Panel`): the slot panel has a small `+` button next to ⓘ
  (before it); it opens a `.menu.addmenu` popup with a search input (filters the agent list by name/mark — the same
  list as the tree on the left) and the matching agents. A click (or Enter on the first match) opens that agent as a
  tab in this slot via `addToSlot`: an agent already a tab here is just selected; otherwise the action is the same as
  dropping the agent into the slot (`applyDrop` — moves it from another slot or appends a tab) and the slot becomes
  active. An empty slot shows the same `+` button (top-right corner). `style.css`: `.ph .k.add`,
  `.panel.empty .k.add`, `.menu.addmenu`, `.addmenu .addq/.list/.it-a`.
  `Test: panel/tests/test_web_static.py::Static::test_the_slot_panel_has_an_add_agent_button`.
- **Document tabs in a slot and the file overlay** (`panel/web/views/sessions.js`, `views/sessions/slot.js`,
  `views/sessions/docview.js`, `views/sessions/links.js`, `views/sessions/term.js`, `ui/md.js`, `ui/mermaid.js`,
  `collectors/doc.py`, `GET /api/doc?path=…[&node=…]`): a document is a slot tab like an agent — its token in `o=` is
  `doc~<base64url(abs path)>` (alphabet without `+ ! *`, so `parseSlot`/`showSlot` keep it), the tab label is the file
  name (📄) and the body is a viewer instead of the terminal. `DocTab` fetches `/api/doc?path=…` (polled every 10 s
  while visible and by ↻) and shows `DocBody`: `*.md`/`*.markdown` with the small escaping renderer `ui/md.js`
  (headings, lists, quotes, fenced code, GFM tables, inline code/bold/italic/strike/links; a ```mermaid fence becomes
  `<pre class="md-mermaid">` drawn as a diagram by `ui/mermaid.js` — the vendored `vendor/mermaid.min.js` (11.4.1) is
  loaded lazily on the first diagram, `securityLevel: "strict"`, HTML labels off; a syntax error keeps the source and
  marks the block `md-mermaid-err`; a `#L<n>` link anchor becomes `data-line`) and other text as the source view with
  line numbers; a relative markdown link becomes an in-panel link (`data-doc` → `resolve`) that opens the target as a
  new tab of the same slot (`addToSlot`). Doc tabs close, pin, drag/reorder and move between slots and take part in
  saved layouts. Adding: the slot's `+` menu accepts a document path (a query starting with `/` or `~/`) as the first
  entry; a link `#/sessions?doc=<abs or ~/path>` (encoded) puts the document into a slot on load (`docLink` →
  `place(docTok(path))`, like `a=<agent>` for the card) and `doc=` disappears into the state `o=`.
- **File from a terminal link — the overlay** (`views/sessions/links.js`, `views/sessions/docview.js`,
  `views/sessions/slot.js`): a path printed by an agent in the terminal is clickable. `Term`, once ttyd has created
  `window.term`, registers an xterm.js link provider (`attachLinks`; the pure part `findLinks`/`absPath` runs in node
  for the test): absolute paths (`/a/b…`), `~/…`, `./…`, `../…`, relative paths whose last segment has a known
  extension (a bare `context.md` too), optionally `:line[:col]`, and `file:///…`; http(s) URLs stay with ttyd's
  WebLinksAddon (overlapping candidates are skipped). Relative ones are resolved against the session's cwd (`item.cwd`
  in `/api/tree` — the local session file's cwd, or the node's answer for a remote agent). A click opens `DocOverlay`
  over the terminal area below the tab strip in the same slot while the terminal iframe stays mounted: the URL carries
  `ov=<slot>.<src>.<line>.<b64url path>.<b64url agent>` (`ovTok`/`parseOv` in `views/sessions/state.js`, kept by every
  state write), opening is a history entry (browser Back closes the overlay), links inside it and closing replace the
  state; Esc or «← Назад» closes and gives the focus back to the terminal (`termrefocus`) — the terminal's scroll
  (tmux copy-mode), typed input and the iframe itself stay as they were; changing the slot's tab closes the overlay.
  The header: «← Назад», the path, `стр. N` when a line was given, size, mtime, «Исходник»/«Просмотр» for markdown
  (a line target opens the source on that line, highlighted and scrolled into view), ⧉ opens the file as a separate
  DocTab of the same slot, ↻ reloads. A file of a remote agent is read by its node (`node=` → the node's `doc`
  command, see above). Only text, read-only: HTML in markdown is escaped, mermaid is strict.
- **Links clicked in the panel — routing through `/api/open`** (`collectors/openlink.py`, `views/sessions/links.js`,
  `views/sessions/term.js`, `views/sessions/docview.js`, `views/agent.js`, `POST /api/open`): an http(s) link clicked
  in the panel is not opened by the browser that shows the page; the page posts `{"url": …}` to `/api/open` and the
  server runs the opener command from config `link.open` (a non-empty list of strings, the URL appended as the last
  argv element, no shell; default `["xdg-open"]` — the system https handler, e.g. `browser-router` with its per-domain
  rules) detached (`start_new_session`, output to `/dev/null`). Only `http`/`https` with a host, no whitespace or
  control characters, at most 4096 characters; anything else, a bad body or a failed spawn answers `{"ok": false,
  "error": …}` with 400 (403 for a foreign Origin, as for every POST). Where it is wired: in the terminal `Term` wraps
  `window.open` of the ttyd iframe (`routeWindowOpen` in `views/sessions/links.js`): ttyd's WebLinksAddon and xterm's
  OSC8 both click through a bare `window.open()` and then set `location.href` — the wrapper sends that URL to
  `openLink` (`fetch('/api/open')`); external links in rendered markdown (`DocBody`, `ui/md.js`) are intercepted on
  click instead of following `target="_blank"`; the agent card's inbox feed turns bare URLs into links (`linkText` in
  `views/agent.js`) opened the same way. The rest of the terminal link provider (paths, `file://`) is unchanged.
  The server reads only a regular text file whose real path is inside the panel user's home
  directory (`~` expands to it, symlinks out are refused), refuses binaries (NUL byte) and files over 2 MB, refuses
  secret files before reading them (`{error, path}`: a `key` file under `~/.config/providers/*/`, `.env`/`*.env`,
  `.netrc`, `credentials*`, anything under `~/.ssh/`, `~/.gnupg/`, `~/.config/aimost/bots/`, and owner-only (no
  group/other bits) files whose name has key/token/secret), answers 200 `{path, name, size, mtime, content}` or
  `{error, path, name, size?, mtime?}`; no cache.
  `/api/role?days=` is parsed as an int, clamped to 1..365, a bad value falls back to 3.
  `Test: panel/tests/test_doc.py` (`test_secret_files_are_refused_unread`), `panel/tests/test_registry.py::T::test_migrate_keeps_the_legacy_rank_whatever_the_state_dir_is_called`, `panel/tests/test_doc.py::Api::test_role_days_is_parsed_clamped_and_never_a_500`, `panel/tests/test_openlink.py`, `panel/tests/test_web_static.py::Static::test_document_tabs_live_in_the_slot_tab_strip_and_open_from_a_doc_link`, `panel/tests/test_web_static.py::Static::test_a_terminal_path_link_opens_a_file_overlay_and_esc_returns_to_the_same_terminal`, `panel/tests/test_web_static.py::Static::test_terminal_links_recognise_paths_relative_to_the_session_cwd_with_line_numbers`, `panel/tests/test_web_static.py::Static::test_markdown_draws_mermaid_and_keeps_line_anchors`, `panel/tests/test_web_static.py::Static::test_links_clicked_in_the_panel_open_through_api_open`. The live browser check is `panel/tests/file-viewer.check.py`.
- **Zen mode** of **Сессии** (`z=1` in the address, kept by every state write in `writeState`): only the slots stay —
  the left navigation (`#nav`, `app.js`) and the `#side` panel with its gutter (`views/sessions.js`) get `.zen-hide`
  (`display:none`) and are not unmounted, so the sidebar/tree state is kept; everything else in the URL
  (`s`, `o`, `i`, `f`, `a`, `l`, `c`, `ct`) is left as it was — an open card/info stays inside its slot and exiting
  restores everything. Enter: `#zen-on` (`⛶ zen`) in the sidebar header; exit: `#zen-exit` (floating button,
  bottom-right) or Esc — Esc works only with the page focused and no overlay/input open (menus, modals, a slot's
  info card and inputs take Esc first; the terminal iframe gets its own keys). A link or reload with `z=1`
  restores the mode. `style.css`: `.zen-hide`, `.sidetoggle`, `#zen-exit`.
  `Test: panel/tests/test_web_static.py::Static::test_zen_mode_hides_chrome_and_lives_in_the_address`.
- **Side panel collapse** of **Сессии** (`sb=1` in the address, kept by every state write in `writeState`): the
  `#side` panel (category/agent tree, schemes, layouts, providers, inbox mode) shrinks to a narrow strip with a `»`
  button (`#side-on`); the slots take the freed space and the gutter is hidden (`.side-hide`). Collapse: `«`
  (`#side-off`) in the sidebar header next to zen; expand: click `#side-on` — the width from `ui.sideW`
  (`localStorage`) is kept, so the panel comes back as it was. The mode lives in the URL like zen (`z=1`) and the
  limits block (`l=1`): a link, reload, F5 or back restores it predictably, while widths and fractions stay in
  `localStorage` as browser preferences. In zen mode `#side` is hidden entirely (`.zen-hide` comes first in the
  class), so the two never conflict. The palette (`Ctrl+Alt+P`) can collapse/expand it too («панель слева»).
  `style.css`: `#side.side-collapsed`, `.sidetoggle`, `#side-on`, `.side-hide`.
  `Test: panel/tests/test_web_static.py::Static::test_the_side_panel_collapses_to_a_strip_and_its_state_is_in_the_address`.
- **Sticky header collapse** of **Сессии** (`st=1` in the address, kept by every state write in `writeState` and by
  `loadLast`): the sticky `#sidetop` module of the sidebar (collapse and zen buttons, layouts, providers,
  inbox mode, search) folds into one compact row — the expand button `⌄` (`#top-on`), the pin menu
  `⋯` (`#pins-btn`) and the search input `#q` — and stays sticky while the tree scrolls under it. Which pieces stay
  visible while folded is a browser preference: the pinned pieces (`localStorage` `ui.stPins`, `useLocal`) are chosen
  in the `⋯` menu (`ST_PIECES`: side panel, zen, schemes, providers, inbox mode — ☑/☐, closed by a
  click outside or `Esc`, fixed-positioned like the slot's `+` menu) and shown as compact chips; `Провайдеры` and
  `✉ Режим ящика` are jumps that expand the header (`l=1`) rather than direct actions. The header buttons live in
  their own `#stbar` bar (`display:flex`); disclosure triangles across the panel are one shared svg chevron (`Chev`
  in `ui/kit.js`, `.chev`, rotated when open). The unread count is a small digit on the corner of the inbox-mode icon
  (`.ubc`, `.ibm.ic.hasub`) rather than a separate `✉ N` badge in the meta row. The split follows the canon:
  the fold is page state and lives in the URL next to `z=1`/`sb=1`/`l=1` (a link, reload, F5 or back restores it),
  while the pins stay in `localStorage` like `ui.sideW` — a link should not carry the author's curation to its
  receiver, and frequent pin toggles would churn the URL. In zen the sidebar is hidden entirely (`.zen-hide` comes
  first), so the two never conflict. `style.css`: `#sidetop.top-collapsed`, `.menu.pinmenu`.
  `Test: panel/tests/test_web_static.py::Static::test_the_sidetop_module_collapses_to_a_compact_row_with_pinned_pieces`.
- **Quick access palette** (`Ctrl+Alt+P`; `panel/web/ui/quick.js`, mounted by `app.js` on every section):
  a centered dialog (`#qa-bg`/`#qa`) with a search input and a filtered list (case-insensitive over label, subtitle
  and keywords) of panel **sections** (Сессии, Внимание — open/close the window, Расходы, Конструктор), session
  **commands** (zen mode on/off, every slot scheme from `SCHEMES`, saved layouts from `/api/layouts`) and **agents**
  from `/api/tree` (the same tree as the sidebar; choosing one opens its card in a slot via `a=<name>` in the
  address). `↑`/`↓` move the selection, `Enter` runs it, a click runs it, `Esc` or a click on the backdrop closes;
  the selected row is kept in view. Data is fetched fresh on open. Actions go through `navigate` (the URL is the
  state); in zen mode the palette opens over the slots and commands keep `z=1`. The hotkey (`isPaletteKey` in
  `ui/kit.js`): in the browser `Ctrl+Alt+P`, not `Ctrl+Shift+P` (Firefox keeps that one for a new private window and
  a page cannot cancel it — the event never reaches the page); in the Electron app window `Ctrl+Shift+P` too (+
  `IS_ELECTRON`, the user agent contains `Electron/`), and `Ctrl+Alt+P` works everywhere; the hint line names the
  app's key. It is caught in the capture phase on `window` (works over inputs without breaking typing) and, when focus is inside a ttyd terminal iframe, by
  `Term` in `views/sessions.js`, which intercepts the same keys, prevents them reaching the terminal and dispatches
  `quick-open` to the parent. `style.css`: `#qa-bg`, `#qa`, `#qa .qa-it`, `.qa-tag`, `.qa-sub`, `.qa-hint`.
  The palette is not a dialog: it keeps its own overlay and does not go through `Modal`.
  `Test: panel/tests/test_web_static.py::Static::test_quick_access_palette_opens_on_ctrl_alt_p_and_runs_items`.
- Sections: **Сессии** (categories tree, slots with ttyd terminals per tmux window, agent card with context chart,
  compactions, spend — per subscription the $ where priced and the role's percent of that subscription's limit
  windows from `/api/role` (`providers`), wake-ups, params, actions), **Конструктор** (form "new agent": role or
  directory → dry launch → `aia tab open … --new`), **Расходы** (providers and subscriptions: limit cards merged with
  spend by provider for the chosen period — `GET /api/usage-providers?days=N` + `GET /api/limits` — family totals, the
  tokens line with the output-money part (`output_cost_usd`) and the live sessions standing on the provider now
  (`GET /api/provider-sessions`: `{alias: [name, …]}`, names link to the agent card in «Сессии»; `usePoll` follows the
  `tree` topic, 60 s), one row per provider, collapsed by default (alias, family, share, limit windows %, answers, $, output $,
  live sessions count); column headers above the rows (`.pv-cols`: подписка, семья, доля, 5h, week, month, другие
  окна, ответы · $, сессии — the same grid as the row's `.pv-head`); a failed limits source keeps its last known
  windows and balances from the limits cache on the row and shows the «ошибка» and «устарело» badges; a click
  expands its detail (`GET /api/usage-provider?alias=…&days=N`: models, UTC days,
  peak / off-peak money) without collapsing the others — the expanded ones are listed in the address
  (`#/usage?p=<alias>,<alias>`); sorting by spend (default) / alias / week window / requests / manual (`so=` in the
  address), manual order by dragging the ⋮⋮ grip (kept in the browser `localStorage ui.provOrder`); then the DeepSeek
  block, the by-model chart, `aia dashboard` in an iframe behind nginx `usage.localhost`,
  and at the very bottom the **Роли за N д** table (`GET /api/usage-roles?days=N`: the same numbers as
  `aia usage report` — per role and subscription $ and `limit_pct`)), **Внимание** overlay (`/api/attention`).
- The list also carries a live background session (`claude --bg`) that has no tmux window: its item comes from the live
  session files of `~/.claude/sessions` (mark and status as from them, `mux: bg`), its slot is a note instead of a
  terminal (`aia tab attach <name>`) with a «Во вкладку» button (`id="bg-to-tab"`: `aia up <name>`, which stops the
  background one and opens a tmux tab resuming its conversation), and the card's actions work as for any live agent.
  Without it such a session was listed as «не запущен» and ▶ met `aia up: … is already live`. A session whose name is
  derived by the harness (`nameSource: "derived"` in `~/.claude/sessions/*.json`) is not an agent: one-shot `claude -p`
  helpers (the ai-most wake courier runs in `~/.local/state/aimost/wake` and is named `wake-<hex>`) live a moment and the
  panel neither shows nor registers them; `/api/agent/new` does not count their names as taken.
  `Test: panel/tests/test_sess_index.py`.
- One-shot sessions (`--ephemeral` on `aia up` / `aia tab open|bg`: `AIA_EPHEMERAL=1` in the session's environment;
  `recipe.record` marks the recipe `ephemeral: true`; review sessions and harness workers start with the flag): `build_tree`
  forgets a stopped ephemeral agent from the registry — no «не запущен» stand-in under its name (a live one is shown as
  any agent; the recipe, transcript and usage stay); `aia forget <name>… | --match GLOB [--stopped]` and the «Убрать из
  списка» action remove names by hand.
  `Test: panel/tests/test_mcode.py::Registry::test_a_stopped_ephemeral_session_is_forgotten_from_the_registry`,
  `panel/tests/test_actions.py::T::test_ephemeral_names_reads_the_recipe_mark`, `tests/test_forget.py`.
- Actions are an allow-list (`up`, `restart`, `compact`, `close`, `forget`, `config`, `copy`), names must be known agents, providers
  config keys; every action is logged; commands run without a shell; `POST /api/action` takes `model` for `up` and
  `restart` (passed as `--model`; refused for other actions and for remote agents; a bad model string is refused) and
  the journal detail names `provider=… model=…`; a real `up`, `restart` or `close` runs in a thread and `POST /api/action`
  answers `{job: id}` at once — a restart is longer than a reverse proxy waits (nginx: 60 s) — the page reads the result
  from `GET /api/job?id=` (`{done: false}` until it ends, then `{done: true, rc, out, cmd}`; unknown id 404; a bad request
  is still a 400 before any job starts; a command over 2 minutes ends as `rc 124`; jobs are kept 10 minutes).
  `Test: panel/tests/test_builder_api.py::Api::test_long_action_answers_at_once_with_a_job_and_the_result_comes_later`,
  `panel/tests/test_builder_api.py::Api::test_a_bad_long_action_is_a_400_not_a_job`,
  `panel/tests/test_builder_api.py::Api::test_a_crashing_long_action_ends_as_a_failed_job`. The panel first shows a dry run and runs after
  confirmation. `aia restart ask` is the per-agent path for agents.
  `Test: panel/tests/test_actions.py`, `panel/tests/test_registry.py`.
  Double click and locks: the server allows one in-flight real action per (name, action) — a second identical request
  while the first runs is a `409` with "already running" (a long action holds the claim until its job ends); the core
  locks (`docs/session-lifecycle.md`, Locks) cover the `aia` subprocesses it runs, and an engine refusal "is busy"
  (exit code 3 of `aia restart|up|close`) comes back as a result with `rc 3` and a readable `out` starting "Занято",
  not a crash. Before a real `up` the panel removes an orphaned tmux window of that name only under the session lock
  (`locks.session(name, wait=0)`); when another action holds it, the window is left alone.
  `Test: panel/tests/test_builder_api.py::Api::test_a_second_identical_action_in_flight_is_a_409`,
  `panel/tests/test_actions.py::T::test_a_busy_refusal_of_the_engine_is_a_readable_error`,
  `panel/tests/test_actions.py::T::test_claim_refuses_the_same_name_and_action_twice`,
  `panel/tests/test_actions.py::T::test_clear_stale_leaves_the_window_when_the_session_is_locked`.
- The agent card's control has a model select beside the provider one: options come from `GET /api/provider-models`
  (`{alias: [model, …]}`: `model`, `ANTHROPIC_DEFAULT_{OPUS,SONNET,HAIKU}_MODEL` and `aia.max_context` keys of the
  provider profiles of the configured aliases; no secrets, a missing profile is skipped); the chosen model is sent in
  both `POST /api/action` bodies. `Test: panel/tests/test_actions.py::T::test_provider_models_from_profiles`.
  `GET /api/provider-defaults` answers `{alias: model}` — the provider's default model (`model` / `ANTHROPIC_MODEL` of
  its profile or config object; plain `claude` — `sonnet`). In the configuration tab the model list is only the provider's
  models; on a provider switch the model becomes the last one chosen for that provider (remembered in the browser,
  `localStorage` `modelByProvider`) if it is in the provider's list, else the provider's default
  (`modelForProvider`) — not an empty field and not the old provider's model; the old provider's model is no longer
  offered as an option.
  `Test: panel/tests/test_actions.py::T::test_provider_defaults_from_the_profile_the_config_object_and_plain_claude`,
  `panel/tests/test_web_static.py::Static::test_switching_the_provider_sets_its_default_or_last_chosen_model`.
- The Constructor's address keeps the model in `mo=` (`#/builder?t=…&r=…&n=…&d=…&p=…&mo=…`, not `m`: `m` is the
  attention overlay); the form's model select is sent as `model` to `POST /api/agent/new`, and the dry command shows
  `-- --model <m>` (`aia tab open … -- --model <m>`).
  `Test: panel/tests/test_builder.py::New::test_model_rides_as_a_claude_arg_for_role_and_dir`,
  `panel/tests/test_builder_api.py::Api::test_new_with_model_shows_it_in_the_dry_command`.
- **Identity** (the account wrapper, `docs/session-settings.md` «Identity»). `GET /api/identities` answers the sorted names
  (`aia.providers.identities`: executables on `PATH` with a protected prefix, plus the config list; names only, a wrapper is
  never read). The configuration tab has the field «Учётка» in the group «Запуск»: a select of the engine's `choices` with
  «нет» first; «нет» (or «снять») sends `null` — the wrapper is cleared; the whitelist is the engine's `session_edit.KEYS`, so
  the key needs no list of its own. The Constructor has the same select (`i=` in the address, `identity` in
  `POST /api/agent/new`, refused when not in the list; the command gets `--identity <name>` before the claude arguments, the
  journal detail names it). The overview header shows the identity as a small tag (`identity` of `GET /api/agent`, the
  recipe's name only), and the recipe group of «Параметры сессии» has the row «Учётка (identity)».
  `Test: panel/tests/test_identity.py`, `panel/tests/config.check.py`.
- **«Починить обёртку…»** (the wrapper contract, `docs/recipes-and-restart.md` «Wrapper contract»). `GET /api/identity-check?name=<identity>`
  answers `{ok, missing}` (the engine's `aia identity check --json`; a name that is not a discovered identity is 400). The
  configuration tab asks it for the chosen identity (the draft one, else the saved one); when it does not run `AIA_INNER` the field
  shows «Обёртка не исполняет AIA_INNER: смена провайдера не подействует» and the button «Починить обёртку…»: a dialog of the session's
  own tab (`web/ui/modal.js`) shows the diff (`POST /api/action {action: "identity-fix", name: <identity>, dry: true}` = `aia identity
  fix <name> --dry`, a refusal reason is shown as is and «Применить» stays off), «Применить» runs `dry: false` (`--yes`: backup, atomic
  write, re-check) and reports, then «Откатить» (`identity-undo` = `aia identity undo`). Synchronous (a file edit), `name` must be a
  discovered identity, no other parameter; the journal keeps `identity=<name>` only, never the output.
  `Test: panel/tests/test_identity_fix.py`, `panel/tests/config.check.py`.
- **«Копия…»** on the card's «Управление»: a dialog (the shared `web/ui/modal.js`) asks the new name (the «Новый агент» rule:
  lowercase letters, digits, hyphen), «Показать» runs the dry step, «Создать копию» makes it, then «Поднять «<name>»» starts it
  (never pressed by the checks). `POST /api/action {action: "copy", name, to, dry}` runs
  `aia session copy <name> <to> --json [--dry]` (role, identity, provider, flags and settings of the recipe; a fresh
  conversation, a new home); the answer's `result` is the engine's `{from, to, dry, copied}`. `to` must be valid, not the
  source, not a tree name, not a name that has a recipe; provider, model, `force` and `changes` are refused with it, and so is an
  `mcode` window or a remote agent. The journal detail is `to=<new name>` (names only). `up` also accepts a name that has a
  recipe but no window yet (the copy, before its first start).
  The «Поднять» of the dialog and every call of it wait for a `{job}` answer with `finish`, like the card's «Управление».
  Known limits, left as they are: the dialog is temporary and does not put its state in the address; `up` accepts any name
  that has a recipe (the whitelist is the recipe directory, not only the tree); the builder's empty identity («как у роли»)
  and the form's «нет» (clears it) are different words on purpose; the identity list is read with the PATH the `aia`
  subprocesses get.
  `Test: panel/tests/test_identity.py::Actions`, `panel/tests/test_identity.py::Api`, `panel/tests/config.check.py`.
- The agent card has two tabs, «Обзор» (the card above) and «Конфигурация»; the tab is in the address (`&ct=cfg`;
  empty — overview), so reload and Back keep it, and the card switches back when another card opens. The second tab is a
  form of the session's configuration, built from `GET /api/session-config?name=<name>` — `aia.session_edit.show` run in
  process, cached 3 s: 404 for a name the tree does not know or a session without a recipe, 400 for a bad name, a remote
  agent or an `mcode` window (they get no form). Per field: the effective value, its source, the «по умолчанию» button
  (clears the session's own value; not for provider, directory and inbox mode), a mark «после перезапуска» on launch-time
  keys and «ждёт перезапуска» where `pending`; the engine's `detail` text is shown as is. «Сохранить» sends only the
  changed fields as `POST /api/action {action: "config", name, changes: {key: value|null}, dry}` without a dialog (it is
  reversible); engine errors come back per key in `result.errors` and show under the fields; an unsaved draft survives a
  switch of the tab and is marked «есть несохранённое». When the engine reports `written` (keys already stored before a
  later write failed), the form shows «записано: …» above the errors, drops those drafts and reloads from the server; a second
  click on «Сохранить» before the re-render does nothing.
  `Test: panel/tests/test_builder_api.py::Api::test_config_answer_carries_written_keys_through`, `panel/tests/config.check.py`.
- The model field is a select of the chosen provider's models plus «другая модель…» (`web/ui/modelfield.js`; the lists
  come from `/api/provider-models`, none are in the page code; a current value that is not in the list is shown as its
  own option) with the server's `MODEL_RE` rule on the client — the same in the configuration tab, the card's
  «Управление» and the Constructor.
  `Test: panel/tests/test_web_static.py::Static::test_model_and_provider_fields_are_dropdowns_with_an_own_value_escape`.
  `Test: panel/tests/test_builder_api.py::Api::test_session_config_answers_the_engines_show`,
  `panel/tests/test_builder_api.py::Api::test_session_config_refusals`,
  `panel/tests/test_builder_api.py::Api::test_session_config_without_recipe_is_404`.
- Action `config` runs `aia session set <name> <key>=<value>… --json` (plus `--dry`): the keys are the engine's
  `session_edit.KEYS` (one whitelist), a value is a one-line string or number of at most 300 characters (`null` — `default`),
  only the engine's keys (a dict has each once, so the whitelist is the count limit), no shell; `changes` is refused for any other action and for remote agents. For an `mcode` role the API allows only `up`, `restart` and `close` (`force` only for restart and close, where `aia` asks); `config`, `copy`, `compact`, `forget`, `provider`, `model` and `changes` are refused (400, Russian reason).
  `Test: panel/tests/test_builder_api.py::Api::test_mcode_refuses_config_copy_model_changes_and_provider_on_every_path`,
  `panel/tests/test_builder_api.py::Api::test_mcode_up_restart_and_close_are_allowed`. The journal detail is
  `keys=<names>` — never values (they may be paths). `restart` and `close` take an optional `force` (`--force`; refused
  for other actions and for remote agents). A result carries `ask` — a refusal the page turns into a question to the
  person instead of a dead end: `force` when close/restart of a session that is not idle is refused (the question's
  yes retries with `force: true`; force means the person's consent to cut the turn), `restart` when `up` finds the
  session already live (the question's yes runs `restart`). Request bodies up to 12000 bytes; Host and `Origin` checks
  are unchanged.
  `Test: panel/tests/test_actions.py::T::test_config_argv_whitelist_and_dry`,
  `panel/tests/test_actions.py::T::test_config_refusals`, `panel/tests/test_actions.py::T::test_config_keys_are_the_engines_list`,
  `panel/tests/test_actions.py::T::test_config_journal_has_key_names_only_and_result_is_parsed`,
  `panel/tests/test_actions.py::T::test_force_for_restart_and_close`,
  `panel/tests/test_actions.py::T::test_ask_marks_the_refusals_the_panel_asks_about`,
  `panel/tests/test_actions.py::T::test_restart_force_is_journaled_as_a_word`,
  `panel/tests/test_actions.py::T::test_remote_refuses_config_and_force`,
  `panel/tests/test_builder_api.py::Api::test_action_config_runs_session_set_and_dry_writes_nothing`,
  `panel/tests/test_builder_api.py::Api::test_action_config_bad_input_is_400_and_runs_nothing`,
  `panel/tests/test_builder_api.py::Api::test_action_config_and_force_are_refused_for_remote`,
  `panel/tests/test_builder_api.py::Api::test_action_restart_with_force`,
  `panel/tests/test_builder_api.py::Api::test_action_close_with_force_runs_close_force`,
  `panel/tests/test_builder_api.py::Api::test_action_foreign_origin_is_refused`,
  `panel/tests/test_web_static.py::Static::test_the_actions_ask_instead_of_refusing_and_force_means_yes`.
- «Перезапустить с этими настройками» («Поднять…» for a stopped session) is always available for a loaded session (also when
  no launch-time key is pending); it opens an in-page modal (`web/ui/modal.js`: every modal dialog of the panel uses it and its classes `.cmodal*` — the
  native `confirm`/`prompt`/`alert` and hand-made overlays are gone, and `web/ui/dialog.js` (`dialogConfirm`/`dialogPrompt`/`dialogAlert`)
  is a promise on top of the same modal); mounted in the session's own tab (the slot's `.panel` or the side card's `.drawerwrap`, node `.cmodal-host.scoped`; the rest of the window stays usable; without such a container — a node of `document.body` over the whole window; focus moves into it and returns to the opener on close; Esc, a click on
  the overlay and «Отмена» close it at any moment — also while a restart runs: the job goes on, the page stays usable and reports in the jobs bar (`JobsBar`, bottom right: running / ✓ / ✗ with the output, closable); a second restart of the same session waits for the first) that
  names the session, lists the launch-time fields that change (now → new), warns that a restart of a busy session cuts
  its turn (this confirmation is the consent) and shows the dry command from the server (`restart … --force --dry` or
  `up … --dry`). Its «Перезапустить» calls `restart` with
  `force: true` (or `up`) and shows the result inside the modal and in the jobs bar; the form reloads afterwards. The live check
  `panel/tests/config.check.py` (not in the suite) never presses it.
  `Test: panel/tests/test_web_static.py::Static::test_no_native_dialog_and_no_hand_made_overlay_left_in_the_page`,
  `panel/tests/test_web_static.py::Static::test_the_attention_window_is_the_shared_modal`,
  `panel/tests/test_web_static.py::Static::test_the_promises_of_the_page_use_the_shared_dialog_helpers`,
  `panel/tests/test_web_static.py::Static::test_dialog_uses_its_own_classes_and_mounts_in_the_body`.
- MiniMax Code (`mcode`) roles: the ai-most wake list entries with `adapter = "mcode"` (`aia.mcode`; config
  `mcode.wake_list`, default `~/.config/aimost/wake.list`). A live role is a tmux window named after it running
  `minimax-code` (`collectors/mcode.py`: status from the journal tail, model/context from the lower pane line; session id
  from `~/.local/state/aimost/adapters/mcode-sessions.json`). The panel manages them through `aia`: `▶` = `aia up`
  (tmux window in the role's `--cwd` running `mcode --session <id> --model <m> …`), `↻` = `aia restart run` (the window
  is taken down and opened again on the same mapped session), `✕` = `aia close` (TERM, then the window; busy by the
  journal — `--force`); a stopped role of the wake list stays in the tree as «не запущен» with `▶` and its wake-list
  model (not in the registry; no configuration tab, copy, provider, model or
  changes). A stopped role that also has a registry row (a group save with `rank` puts a shown-only name into `agents`)
  is still shown once — as the mcode role, never doubled (a duplicate name would fail the rank check of every
  categories save). `Test: panel/tests/test_mcode.py`,
  `panel/tests/test_mcode.py::Registry::test_a_stopped_mcode_role_in_the_registry_is_shown_once_as_mcode`,
  `panel/tests/test_builder_api.py`, `tests/test_mcode.py`.
- Context percent (`ctx` in the tree and the card, the red limit line of the chart, the card's window line): the panel
  shows the core's window — `claude.session_window` (session setting under the model ceiling, process, `[1m]`,
  `context.windows`, legacy, model rule), asked through `collectors/agent.session_window`; the panel has no resolver of
  its own, so the tree, the chart and the card give one value with its source. A card reads the settings file of the
  session's own config dir (`providers.claude_dir_for` of the recipe's launcher), not always `~/.claude`. The SSE probe
  reads the tree through the 2 s cache and `registry.touch` rewrites `panel.db` only when a row is older than 30 s.
  `Test: panel/tests/test_card_window.py::CardWindow::test_card_window_equals_the_core_with_a_settings_window_above_the_model_ceiling`,
  `panel/tests/test_card_window.py::CardWindow::test_ctx_percent_takes_the_window_from_a_function_of_the_tokens`,
  `panel/tests/test_card_window.py::SettingsDir::test_a_provider_config_dir_settings_file_is_read`,
  `panel/tests/test_card_window.py::Probe::test_two_probes_in_the_cache_window_build_the_tree_once`,
  `panel/tests/test_card_window.py::Probe::test_touch_does_not_rewrite_an_unchanged_row`.
  `Test: tests/test_session_window.py::EachSource::test_process_settings_last_wins`.
- Serving: user services `agents-web.service` (panel), `ttyd-agents.service` (terminals, `127.0.0.1:7682`),
  `tmux-agents.service` (the tmux session `agents`, clean environment: the server's and the `agents` session's environments carry `WAYLAND_DISPLAY` and `DISPLAY` from the unit, and `update-environment` is cleared so a headless attach cannot unset them — the unit starts before the desktop, and a session without them copies only to the tmux buffer, not to the desktop clipboard, and Codex's X11 clipboard fails with no `DISPLAY`; `Test: tests/test_tmux_unit.py`), `aia-dashboard.service`; nginx site
  `agents.localhost` proxies `/term/` to ttyd and everything else to the panel server (which itself proxies `/api/role` to
  the dashboard); the dashboard iframe is allowed
  only for its page via the nginx header override (`deploy/nginx/usage.conf`). ttyd is writable and has no password —
  keep these ports loopback-only.

- **«Провайдеры»** in «Сессии» (the subscription limits block; left column, under «Раскладки»; `web/views/sessions.js`): a collapsible block of the
  subscriptions' limits from `aia limits` — a row per subscription (alias, family, status) with its windows
  (`5h` | `week` | `month`: used %, nearest reset), balances, the journal spend (today / month requests and money)
  and slots capacity; a window at 80 % or more is highlighted (amber, red at 95 %); a failed or unknown source is a
  note on its row and never hides the other rows — a failed source shows `ошибка ×N` (consecutive failed polls) and
  «последний успех <date>» when known, and after `limits.alert_after` (default 3) failed polls the subscription appears
  in the «Внимание» window («Лимиты: сбой источника»). The open state is in the address (`l=1`, kept by every state
  write); the block asks `GET /api/limits` while open (at most once a minute). The collector (`collectors/limits.py`)
  calls `aia.limits.collect` with the config, so it shares `{data}/limits-cache.json` (`limits.max_age`) with the
  CLI and does not poll the sources twice; the server keeps the answer 30 s; an unexpected failure of the layer is
  `{"at", "error": "<type>", "subscriptions": []}`, never a 500 and never a key.
  `Test: panel/tests/test_limits.py::Collector::test_rows_pass_through_with_the_time`,
  `panel/tests/test_limits.py::Collector::test_a_failing_layer_is_an_error_name_and_an_empty_list`,
  `panel/tests/test_limits.py::Route::test_limits_route_answers_the_layer_rows`,
  `panel/tests/test_limits.py::Route::test_a_failing_collector_is_still_a_json_answer`,
  `panel/tests/test_attention.py::T::test_a_limit_source_failing_for_a_series_appears_in_attention`,
  `panel/tests/test_web_static.py::Static::test_limit_errors_show_the_streak_last_ok_and_attention_section`,
  `panel/tests/test_web_static.py::Static::test_the_limits_block_sits_under_the_layouts_and_its_open_state_is_in_the_address`.

- **«Режим ящика»** in «Сессии» (left column, `web/views/sessions.js`): the global inbox mode of ai-most — one value
  for every role, `off` | `cli` | `auto` | `chat` — from `aimost inbox global-mode --json` (`GET /api/session-mode`,
  cached 5 s; the page polls it every 15 s). The current value is highlighted; a click sends `POST /api/session-mode
  {"value": …}` and the collector (`collectors/session_mode.py`) runs `aimost inbox global-mode <value>`; the switch
  works over the personal mode files, `off` removes `.global-mode` (no global mode is set — also what a missing or
  broken file reads as), and `off`/`auto` return every role to its own mode (`aimost` never rewrites a role's file
  for it; under `cli` a live background session stays in `chat`). An old `aimost` without the command or a missing
  one is `{"ok": false, "error": …}` — the block shows «недоступно», never a 500.
  `Test: panel/tests/test_session_mode.py::Collector::test_build_argv_needs_aimost`,
  `panel/tests/test_session_mode.py::Collector::test_state_reads_the_json_and_formats_since`,
  `panel/tests/test_session_mode.py::Collector::test_state_failures_are_ok_false_with_a_reason`,
  `panel/tests/test_session_mode.py::Collector::test_an_old_aimost_without_off_gets_a_clear_error`,
  `panel/tests/test_session_mode.py::Collector::test_set_value_runs_the_command_and_reads_the_state_back`,
  `panel/tests/test_session_mode.py::Routes::test_get_returns_the_global_mode`,
  `panel/tests/test_session_mode.py::Routes::test_post_sets_the_value_and_returns_the_new_state`,
  `panel/tests/test_session_mode.py::Routes::test_post_bad_value_is_400_and_does_not_reach_aimost`,
  `panel/tests/test_web_static.py::Static::test_the_global_inbox_mode_switch_is_in_the_sessions_sidebar`.

- **Метка режима ящика у сессии** (the same section and the agent card): every local role's effective inbox mode —
  `chat` or `cli` — is a small icon right after the status mark in the tree row and the slot tab (💬 for `chat`, ⌨️ for
  `cli`; dimmed when the role's own value is `auto`), and a text badge in the card; its tooltip names
  the personal value (`auto`/`chat`/`cli`) and the source. The tree item carries `inbox_mode` (effective),
  `inbox_mode_value` (the role's own value) and `inbox_mode_src` (`global` | `label` | `background` | `wake list` |
  `own bot` | `default`); `/api/agent` carries `inbox_mode` as `{"mode", "value", "source", "global"}`, `/api/agents`
  a flat `inbox_mode`. Read-only from the bridge's files (`collectors/inbox_mode.py`): `.global-mode`, `<role>.mode`,
  `wake.list`, the bot cache `.modes/<role>` and `bots/*/<role>` — the same rules as `aimost inbox mode` (global
  `chat`/`cli` wins, under `cli` a live background session stays in `chat`; a session started with `--agent` — the
  bridge's `role_session`, marked `role_session: true` on the tree item — counts as background too; personal
  `chat`/`cli`; `auto` derives: background → `chat`, wake list → `chat`, own bot → `chat`, else `cli`). A missing inbox
  dir (no bridge) — no icon; remote nodes have none. The card's «Ящик» block prints «режим ящика: chat (auto → chat) ·
  wake list».
  `Test: panel/tests/test_inbox_mode.py::T::test_no_inbox_dir_means_no_bridge_and_no_fields`,
  `panel/tests/test_inbox_mode.py::T::test_auto_defaults_to_cli_and_global_or_personal_wins`,
  `panel/tests/test_inbox_mode.py::T::test_global_cli_keeps_a_live_background_session_in_chat`,
  `panel/tests/test_inbox_mode.py::T::test_auto_derives_from_background_wake_list_bot_or_default`,
  `panel/tests/test_inbox_mode.py::T::test_bad_files_and_names_are_ignored`,
  `panel/tests/test_inbox_mode.py::T::test_attach_fills_the_tree_item_and_flat_carries_the_mode`,
  `panel/tests/test_agent.py::T::test_card_carries_the_inbox_mode`,
  `panel/tests/test_web_static.py::Static::test_the_inbox_mode_badge_sits_on_every_session_row_and_card`.

### Panel internals: engine import, harness table, status codes, inbox dir

- **One engine import.** `panel/collectors/_engine.py` puts `<repo>/src` on `sys.path` once and imports `aia` (a broken
  engine stops the panel at start, not as empty data in some routes); collectors do `from . import _engine` and never touch
  `sys.path` themselves (`server.py` adds only its own folder). `Test: panel/tests/test_adapters.py::OneEngineImport`.
- **Harness table.** The non-Claude harnesses (`mcode`, `codex`, `opencode`) are one table, `panel/collectors/adapters.py`,
  checked against the core's `aia.harness.ADAPTERS` (same names, same order: the first harness that has a wake-list role
  of a name owns it, so a name is never listed twice). Window facts (`apply_window`), cache cleanup (`forget_except`),
  stopped wake-list roles (`roles`, `stopped_item`), the card (`params.ADAPTER_CARDS`) and the one refusal policy of
  `POST /api/action` (`check_action`: only `up`, `restart`, `close`; no provider, model, settings; `force` only for
  `restart`/`close`) are loops over that table, not a branch per harness; the dispatch rule is the item's launcher, else
  the core's `harness.of`. `Test: panel/tests/test_adapters.py`,
  `panel/tests/test_builder_api.py::Api::test_mcode_refuses_config_copy_model_changes_and_provider_on_every_path`.
- **Status is a code, text is the view's.** A tree item's `status` is one of `working`, `waiting_you`, `idle`,
  `waiting_others`, `stopped`, `unknown` (`panel/collectors/status.py`; neutral words of `aia node tree` map through
  `from_node`); `status_text` carries the Russian label for one release, the web maps code to label and CSS class in
  `web/ui/kit.js` (`STATUS_TEXT`, `statusLabel`, `statusClass` → `s-<code>`) and nothing compares a label (Attention,
  the title counter, provider sessions, the sessions list count by code). `/api/agents` returns both fields.
  `Test: panel/tests/test_status.py`.
- **One inbox directory.** The tree badge (`unread`), the card feed, the change probe, the mode badge and the reminders
  count all ask `collectors/inbox_mode.py` (`inbox_dir`, `state_dir`, `reminders_dir`, `unread_count`) — aimost's own
  rule: `AIMOST_INBOX_DIR`, else `<state>/inbox` with `AIMOST_STATE_DIR` or `$XDG_STATE_HOME/aimost`.
  `Test: panel/tests/test_inbox_dir.py`.

### Panel API (agents use only the read-only GETs)

GET: `/api/agents` (live agents; includes the flat `inbox_mode`), `/api/agent?name=<name>` (card: session, inbox, params, `inbox_mode`), `/api/session-config?name=<name>` (the configuration form's data), `/api/doc?path=<abs>[&node=<node>]` (a text document under the panel user's home — or of a remote node through its `doc` command — for a document tab and the file overlay: `{path, name, size, mtime, content}` or `{error, …}`), `/api/role?name=<name>&days=N`
(proxy to `aia dashboard`), `/api/tree` (categories, slots, nodes), `/api/providers`, `/api/provider-models`
(`{alias: [model, …]}` for the model selects), `/api/roles`, `/api/deepseek`, `/api/proxy` (the failover proxy status as `aia proxy status --json`: `{running, enabled, listen, providers, fallback, key, today_usd, daily_usd, paused}`), `/api/models`, `/api/limits`, `/api/session-mode` (the global inbox mode of ai-most: `{"ok", "value", "at", "since", "error"}`), `/api/usage-providers?days=N` (spend by provider and family from `usage.db`, days 1..30, a bad days is a 400), `/api/usage-roles?days=N` (role spend for the period: the same numbers as `aia usage report` — per role and subscription $ and `limit_pct`; days 1..30, a bad days is a 400), `/api/usage-provider?alias=…&days=N` (one provider: models, days, peak / off-peak; bad alias or days is a 400), `/api/provider-sessions` (`{alias: [name, …]}` — live sessions standing on each provider now: the tree's live items whose launcher is the provider's launcher), `/api/attention` (waiting, unread, desktop notifications, and `limits` — subscriptions failing for `limits.alert_after` consecutive polls),
`/api/actions` (journal), `/api/job?id=<id>` (result of a long action), `/api/groups` (categories `{order, assign, rank, rev}` — `rev` is a `sha1` of the content), `/api/layouts`. POST (Host and `Origin` checked): `/api/action` (the
allow-listed actions, `config` among them), `/api/agent/new` (the «Конструктор» form → `aia tab open`), `/api/session-mode` (`{"value": "auto"|"chat"|"cli"}`, a bad value is a 400), `/api/groups` (with `rev` from the last GET the save is refused with 409 `{error, groups}` when the categories changed meanwhile — the page reads them and applies its change again; without `rev` the POST replaces them whole, as before), `/api/layouts` (the
page's own state). `/api/agents` carries `status` (a code, see above) and `status_text` (Russian); no paths or window ids; `/api/tree` and `/api/agent` do (`cwd`, `window`,
`pid` — the page needs them), so the API is for the person's machine only.
`Test: panel/tests/test_agent.py`, `panel/tests/test_params.py`,
`panel/tests/test_builder_api.py::Api::test_provider_models_endpoint_answers_json`, `panel/tests/test_groups_api.py::Api::test_a_save_on_a_stale_rev_is_refused_with_the_current_categories`.

### Questions

Agents' questions to the owner live in ai-most's registry (`aimost ask`); the panel keeps no copy: it calls
`aimost ask ls --open --json` (`collectors/asks.py`; `ask ls` asks the chat server per card and can take ~15 s, so `latest()` serves the last read at once and refreshes in a thread — the tree and Attention never wait; timeout 40 s), `show <q>` on demand and
`answer <q> --part N (--option n | --text t) --where panel --json`. An aimost without `ask` (or none, or a failing call)
is `available: false`: nothing of the feature is drawn, no error shown.
- `GET /api/asks[?name=<session>]` — `{available, asks, by_role}`; a session's questions match by role name, a terminal
  question also by the session id the card knows. `GET /api/ask?q=<id>` — one question (`show`), 404 when unknown.
  `/api/attention` carries `asks` and `asks_available`; the tree items carry `asks` (the count behind the badge "❓ N").
- Attention (`m=attention`) has a section "Questions of agents": one row per open question (role, title, age, where it
  was asked chat|terminal|local, the mirror's place); the opened one is in the address, `&q=<id>`.
- Answer: only a question without a card in chat (`post` empty) gets buttons per option, a free-text field per part
  (multi-choice: option numbers as text, `1,3`) and `POST /api/ask/answer {q, part, option|text}` — ai-most's result
  (`accepted`, `already` with where, by and the answer, `refused` with why and the card's link) is shown as it is. A
  question with a card shows a link to the chat instead. A terminal question still open in its dialog carries the note
  "open in the terminal of <session>"; the panel does not decide, ai-most does. Typing a choice into an open terminal
  dialog is not done here.
- Guard: the POST has the same protection as the panel's other POSTs (Host and, when sent, `Origin` checked; there is no
  token), so a session could reach it with curl; the `bash-lint` hook refuses a Bash command with the endpoint's path
  and a network tool or client library, with a one-line reason. It stops steered text, not a determined process of the
  same user (the real wall is a separate OS user for agents).
`Test: panel/tests/test_asks.py::Collector`, `panel/tests/test_asks.py::Latest`, `panel/tests/test_asks.py::Answer`, `panel/tests/test_asks.py::Attention`,
`panel/tests/test_asks.py::Routes`, `panel/tests/test_asks.py::Page`,
`tests/test_bash_lint.py::BashLint::test_a_session_cannot_call_the_panels_answer_endpoint`.

### Which browser tab holds a question — `panel/extension/`

A person with many browser tabs does not see which tab holds an open question. `panel/extension/` is a small Chrome
Manifest V3 extension (loaded unpacked, `chrome://extensions` → Load unpacked): its service worker polls the panel's
`GET http://agents.localhost/api/asks` every 2.5 s and keeps the toolbar badge (number of open questions). The tab the
panel reports for an ask — the tab on the ask's `link` (the chat's thread permalink, exact page), else a tab of the
chat's origin — is the tab that "holds" it: the extension marks it with "❓" in the page title (a content script
injected on demand; the chat origin is an optional permission the popup asks for — the panel origin is in the
manifest), and the panel tab (which already shows `(N✋)` in its own title) gets the count too. A newly seen question
raises a desktop notification naming the tab ("Вкладка: <title>"); its click (or the popup's «К вкладке») focuses that
tab, or opens the ask's link when no tab has it. Only the question's title, role and link are used; nothing leaves the
machine; no chat host is hardcoded. Files: `manifest.json`, `logic.js` (pure matching), `background.js`, `content.js`,
`popup.html|js`, `icon.png`, `README.md`.
`Test: panel/tests/test_extension.py::Manifest`, `panel/tests/test_extension.py::Logic`.

### The desktop app (Electron)

`panel/electron/` is a thin Electron shell around the same page: a window with its own dock icon and the .desktop
entry «Agents Panel / Панель агентов» (`StartupWMClass=ai-most-agents-panel`), a tray icon (show/hide, palette, open in
browser, reload, quit), close hides to the tray (`Выход` in the tray menu quits), one instance (a second launch
reveals the window), window bounds and the last address in `<userData>/window.json` (the address is the page state —
section, layout, open card, hash included; it is saved as the page loads and navigates, and the next start reopens
the same layout; `AIA_PANEL_URL` overrides it and becomes the saved one), and the global palette hotkeys
`Ctrl+Shift+P` and `Ctrl+Alt+P` — reveal the window and press the panel's own quick-access hotkey inside it (a
`KeyboardEvent` on `window`; the page's `quick.js` listens in the capture phase). The shell loads only `http://agents.localhost/` (env `AIA_PANEL_URL`): `agents.localhost` and
`usage.localhost` stay in the window (the dashboard iframe), any other link opens in the browser; notifications and
clipboard are allowed; the page is sandboxed (`contextIsolation`, no node, `backgroundThrottling: false` — the panel
polls). `--hidden` (or `AIA_PANEL_HIDDEN=1`) starts in the tray (the autostart entry).
`deploy/install-panel-electron.sh` runs `npm install` + `node_modules/electron/install.js` (Electron 45 has no
postinstall script), writes `~/.local/bin/aia-panel` and the .desktop entry, `--autostart` adds the hidden autostart
entry, `--check` smoke-runs the shell (`AIA_PANEL_SMOKE=1` prints one JSON line: URL, title, the hotkey registration)
and `--remove` takes the entries away. The Chromium sandbox: the wrapper runs with the sandbox when
`node_modules/electron/dist/chrome-sandbox` is root-owned setuid (`0:4755` —
`sudo chown root:root …/chrome-sandbox && sudo chmod 4755 …/chrome-sandbox`, the same helper Google Chrome ships as
root setuid; the installer's final report prints it when the sandbox is off) and otherwise falls back to
`--no-sandbox` (Ubuntu's AppArmor restricts unprivileged user namespaces for
apps outside the chrome-sandbox package; the shell loads only the local panel; a fresh `npm install` resets the helper
to the user, the wrapper notices). It passes `--ozone-platform=x11` when
`DISPLAY` is set (XWayland gives a stable WM_CLASS and the X grab for the global hotkey; without X Electron picks its
own platform). A Wayland-native start was tried first: no X window for the .desktop entry and the hotkey grab is
unreliable.
`Test: panel/tests/test_electron.py`.
