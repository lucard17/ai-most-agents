"""Small Mem0 server: the mem0 library (Qdrant + OpenAI-compatible LLM and embedder) behind REST and an MCP endpoint.

REST: GET /health, POST /memories, POST /search, GET /memories, DELETE /memories/{id}.  MCP (streamable HTTP): /mcp.
Everything is configured by environment; a bearer token (MEM0_API_TOKEN) is required when set.
"""
import hmac
import os

import uvicorn
from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from mem0 import Memory
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse

E = os.environ.get
DIMS = int(E("MEM0_EMBED_DIMS", "1024"))
CONFIG = {
    "vector_store": {"provider": "qdrant", "config": {
        "host": E("QDRANT_HOST", "qdrant"), "port": int(E("QDRANT_PORT", "6333")),
        "collection_name": E("MEM0_COLLECTION", "memories"), "embedding_model_dims": DIMS}},
    "llm": {"provider": "openai", "config": {
        "model": E("MEM0_LLM_MODEL", "deepseek-chat"), "api_key": E("MEM0_LLM_API_KEY"),
        "openai_base_url": E("MEM0_LLM_BASE_URL", "https://api.deepseek.com"), "temperature": 0.1}},
    "embedder": {"provider": "openai", "config": {
        "model": E("MEM0_EMBED_MODEL", "BAAI/bge-m3"), "api_key": "none",
        "openai_base_url": E("MEM0_EMBED_BASE_URL", "http://tei:80/v1"), "embedding_dims": DIMS}},
    "history_db_path": E("MEM0_HISTORY_DB", "/data/history.db"),
}
TOKEN = E("MEM0_API_TOKEN", "")
DEFAULT_USER = E("MEM0_DEFAULT_USER", "shared")
_memory = None


def memory():
    global _memory
    if _memory is None:
        _memory = Memory.from_config(CONFIG)
    return _memory


mcp = FastMCP("mem0", host="0.0.0.0", port=int(E("PORT", "8780")),
              transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False))


@mcp.tool()
def add_memory(text: str, user_id: str = DEFAULT_USER) -> dict:
    """Store a fact or a short dialog excerpt; facts are extracted and deduplicated."""
    return memory().add([{"role": "user", "content": text}], user_id=user_id)


@mcp.tool()
def search_memory(query: str, user_id: str = DEFAULT_USER, limit: int = 5) -> dict:
    """Search stored memories by meaning."""
    return memory().search(query, filters={"user_id": user_id}, top_k=limit)


@mcp.tool()
def list_memories(user_id: str = DEFAULT_USER) -> dict:
    """List stored memories of one user id."""
    return memory().get_all(filters={"user_id": user_id})


@mcp.tool()
def delete_memory(memory_id: str) -> dict:
    """Delete one memory by id."""
    return memory().delete(memory_id)


@mcp.custom_route("/health", methods=["GET"])
async def health(request: Request):
    return JSONResponse({"ok": True})


@mcp.custom_route("/memories", methods=["POST", "GET"])
async def memories(request: Request):
    if request.method == "GET":
        uid = request.query_params.get("user_id", DEFAULT_USER)
        return JSONResponse(await run_in_threadpool(lambda: memory().get_all(filters={"user_id": uid})))
    b = await request.json()
    msgs = b.get("messages") or [{"role": "user", "content": b.get("text", "")}]
    return JSONResponse(await run_in_threadpool(
        lambda: memory().add(msgs, user_id=b.get("user_id", DEFAULT_USER), infer=b.get("infer", True))))


@mcp.custom_route("/search", methods=["POST"])
async def search(request: Request):
    b = await request.json()
    return JSONResponse(await run_in_threadpool(lambda: memory().search(
        b["query"], filters={"user_id": b.get("user_id", DEFAULT_USER)}, top_k=int(b.get("limit", 5)))))


@mcp.custom_route("/memories/{memory_id}", methods=["DELETE"])
async def delete(request: Request):
    return JSONResponse(await run_in_threadpool(lambda: memory().delete(request.path_params["memory_id"])))


class Auth:
    """Bearer-token check in front of every path except /health."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if TOKEN and scope["type"] == "http" and scope["path"] != "/health":
            got = dict(scope["headers"]).get(b"authorization", b"").decode().removeprefix("Bearer ")
            if not hmac.compare_digest(got, TOKEN):
                return await JSONResponse({"error": "unauthorized"}, status_code=401)(scope, receive, send)
        await self.app(scope, receive, send)


def build_app():
    app = mcp.streamable_http_app()
    app.add_middleware(Auth)
    return app


if __name__ == "__main__":
    uvicorn.run(build_app(), host="0.0.0.0", port=int(E("PORT", "8780")))
