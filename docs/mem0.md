# Mem0 block (shared memory)

`deploy/mem0/` + `bin/aia-mem0`: a compose project with Qdrant, an embedder (`BAAI/bge-m3` on CPU through the
text-embeddings-inference image) and a small server on the mem0 library with REST and an MCP endpoint; facts are
extracted by DeepSeek through its OpenAI-compatible API (never an Anthropic endpoint). Ports bind to 127.0.0.1, every
container has `mem_limit` and `restart: unless-stopped`, one named network, data and the key-bearing env file live in the
user state dir, not in git. Details, images and the MCP connection line — `deploy/mem0/README.md`.

Rules: the block does not connect to live sessions by itself; `aia-mem0 status` is healthy only when all containers are
healthy and a search round-trips; the key is only read from the key file the config names and never printed.
Test: `deploy/container/tests` do not cover it; checked live (add, search, delete) on the day of introduction.
