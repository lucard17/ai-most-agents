# Mem0 block: shared memory for agents

Three containers in one compose project (`aia-mem0`, one named network `aia-mem0`), started by `bin/aia-mem0`:

| Service | Image (pinned) | What | Memory limit |
| ---- | ---- | ---- | ---- |
| `qdrant` | `qdrant/qdrant:v1.21.0@sha256:2cbc…` | vector store | 1 GB |
| `tei` | `ghcr.io/huggingface/text-embeddings-inference:cpu-1.10@sha256:6575…` | embeddings `BAAI/bge-m3` (1024 dims) on CPU, OpenAI-compatible `/v1/embeddings` | 8 GB (about 3.8 GB used, a start peak of about 5 GB) |
| `mem0` | built from `app/` on `python:3.12-slim@sha256:df5f…`, `mem0ai==2.2.1` | REST and MCP in front of the mem0 library; fact extraction by DeepSeek (`deepseek-chat`, OpenAI-compatible API) | 1 GB |

All have `restart: unless-stopped` and a healthcheck. Only `mem0` publishes a port: `127.0.0.1:8780` (`AIA_MEM0_PORT`).

## Why this shape (what upstream gives)

Checked 26.12.2026 against the upstream repo: the old `openmemory` folder (OpenMemory with its MCP server) is gone; the
only official self-host is `server/` (REST API, dashboard, Postgres + pgvector, bundled LLM providers openai /
anthropic / gemini, no MCP, no Qdrant). It does not fit (Qdrant, DeepSeek, MCP), so the block uses the mem0 **library**
(it supports Qdrant, an OpenAI-compatible LLM with `openai_base_url`, and an OpenAI-compatible embedder) in a ~100-line
server `app/server.py` that adds REST and an MCP endpoint (`mcp` 1.x `FastMCP`, streamable HTTP). Embedder: the TEI CPU
image is the simplest path to bge-m3 without torch in our image; its first start downloads the model (about 2.3 GB, into
the cache volume). The LLM is DeepSeek only, never an Anthropic endpoint; mem0 telemetry is off.

## Start, stop, state

```
bin/aia-mem0 up        # prepares the state dir and the env file, builds the image, starts the three containers
bin/aia-mem0 status    # containers + a search round-trip through the API
bin/aia-mem0 down
```

State is outside git, in `AIA_MEM0_DATA` (default `~/.local/state/ai-most-agents/mem0/`): `qdrant/` (vectors),
`tei-cache/` (the model), `history/` (mem0's edit history, SQLite), `mem0.env` (mode 600: `MEM0_LLM_API_KEY` copied from
the key file the config names, `deepseek.key_file` + `key_var`, or `MEM0_DEEPSEEK_KEY_FILE` / `MEM0_DEEPSEEK_KEY_VAR`;
and a generated `MEM0_API_TOKEN`). Delete `mem0.env` to regenerate it. `.env.example` lists the names.

Backup: `bin/aia-mem0 down`, then copy the state dir (`qdrant/` + `history/` are enough; `tei-cache/` is re-downloaded),
then `up`. A live copy of `qdrant/` is not consistent.

## Use

CLI (user id `AIA_MEM0_USER`, default `shared`): `bin/aia-mem0 add TEXT | search QUERY | list | rm ID`.

REST (bearer token from `mem0.env`): `GET /health` (no token), `POST /memories {"text"|"messages", "user_id", "infer"}`,
`POST /search {"query", "user_id", "limit"}`, `GET /memories?user_id=`, `DELETE /memories/{id}`.

MCP (tools `add_memory`, `search_memory`, `list_memories`, `delete_memory`), endpoint `http://127.0.0.1:8780/mcp`:

```
claude mcp add --transport http mem0 http://127.0.0.1:8780/mcp --header "Authorization: Bearer <MEM0_API_TOKEN>"
```

On a remote node the port stays on 127.0.0.1 there; reach it over an ssh tunnel
(`ssh -N -L 8780:127.0.0.1:8780 <node>`) and use the same URL. Agents of different roles share facts through one
`user_id`, or keep their own by passing another.

## Reuse

The same files run on a node or in the analyst container: copy `deploy/mem0/` and `bin/aia-mem0`, set `AIA_MEM0_DATA`
and the key file; nothing in them is host specific.
