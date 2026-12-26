#!/usr/bin/env python3
"""A stand-in for the model endpoint (Anthropic messages API): answers every request with the text "ok" and ends the turn.
Only for the container tests: the session of a real Claude Code binary then finishes its turns, so its Stop hook fires.
A prompt with a marker (ASK-ONE, ASK-TWO, ASK-MULTI, ASK-LONG, ASK-MIX) is answered with an AskUserQuestion tool call
instead, so that the real question dialog opens; the tool result that follows is answered with "ok".
Usage: fake_model.py <port>"""
import json
import os
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer


def _q(header, question, options, multi=False):
    return {"header": header, "question": question, "multiSelect": multi,
            "options": [{"label": a, "description": b} for a, b in options]}


COLOR = _q("Color", "Which color should the button be?",
           [("Red", "warm and loud"), ("Green", "calm"), ("Blue", "neutral")])
SIZE = _q("Size", "Which size should it have?", [("Small", "fits a phone"), ("Large", "fills the screen")])
PARTS = _q("Checks", "Which checks should run before the release?",
           [("Unit tests", "fast"), ("Linter", "style only"), ("End to end", "slow but real")], True)
LONG = _q("Деплой", "Как выкатывать новую версию сервиса на боевые хосты, если ночью идёт большая загрузка данных, "
          "а половина машин уже обновлена на прошлой неделе и откатывать их нежелательно, потому что миграции базы "
          "данных там уже применены и обратного пути без простоя нет?",
          [("Подождать до утра и выкатить всё разом под присмотром дежурного инженера",
            "безопаснее всего, но задержка на полсуток и весь релиз переезжает на рабочий день, когда клиенты активны"),
           ("Катить по одному хосту прямо сейчас", "быстро, но при сбое загрузка встанет на середине")])
MD = _q("Md", "Use `make build` or **make all** for the _release_?\nSecond line of the question.",
        [("`make build`", "one target"), ("**make all**", "every target")])
PREVIEW = {"header": "Layout", "question": "Which layout?", "multiSelect": False, "options": [
    {"label": "Left", "description": "menu on the left", "preview": "[menu][page]"},
    {"label": "Top", "description": "menu on top", "preview": "[menu]\n[page]"}]}
MARKERS = {"ASK-MD": [MD], "ASK-PREVIEW": [PREVIEW], "ASK-ONE": [COLOR], "ASK-TWO": [COLOR, SIZE], "ASK-MULTI": [PARTS], "ASK-LONG": [LONG],
           "ASK-MIX": [PARTS, COLOR]}


def asked(body):
    """The questions the last user message asks for by a marker; None — answer with text (also after the tool result,
    and for the side requests of Claude Code that carry no tools)."""
    if not any(t.get("name") == "AskUserQuestion" for t in body.get("tools") or []):
        return None
    msgs = body.get("messages") or []
    last = max((i for i, m in enumerate(msgs) if m.get("role") == "assistant"), default=-1)
    texts = []
    for m in msgs[last + 1:]:  # what came after the model's last answer: the prompt, or the tool result
        content = m.get("content")
        if isinstance(content, str):
            texts.append(content)
            continue
        for b in content or []:
            if isinstance(b, dict) and b.get("type") == "tool_result":
                return None
            if isinstance(b, dict):
                texts.append(str(b.get("text") or ""))
    content = " ".join(texts)
    for marker, questions in MARKERS.items():
        if marker in content:
            return questions
    return None


def sse(event, data):
    return ("event: %s\ndata: %s\n\n" % (event, json.dumps(data))).encode()


class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    calls = 0
    seq = 0

    def log_message(self, *a):
        pass

    def do_POST(self):
        n = int(self.headers.get("content-length") or 0)
        body = json.loads(self.rfile.read(n) or b"{}")
        if "count_tokens" in self.path:
            return self.send_json({"input_tokens": 10})
        model = body.get("model", "m")
        H.seq += 1  # a unique id: Claude Code folds messages of one id together
        msg = {"id": "msg_%d_%d" % (os.getpid(), H.seq), "type": "message", "role": "assistant", "model": model, "content": [],
               "stop_reason": None, "stop_sequence": None, "usage": {"input_tokens": 10, "output_tokens": 1}}
        questions = asked(body)
        if os.environ.get("FAKE_MODEL_LOG"):
            with open(os.environ["FAKE_MODEL_LOG"], "a", encoding="utf-8") as f:
                f.write(json.dumps({"roles": [(m.get("role"), str(m.get("content"))[-300:]) for m in
                                    (body.get("messages") or [])[-4:]], "asked": bool(questions)}) + "\n")
        if questions:
            H.calls += 1
            block = {"type": "tool_use", "id": "toolu_ask_%d_%d" % (os.getpid(), H.calls), "name": "AskUserQuestion",
                     "input": {}}
            delta = {"type": "input_json_delta", "partial_json": json.dumps({"questions": questions})}
            stop, full_block = "tool_use", dict(block, input={"questions": questions})
        else:
            block, stop = {"type": "text", "text": ""}, "end_turn"
            delta, full_block = {"type": "text_delta", "text": "ok"}, {"type": "text", "text": "ok"}
        full = dict(msg, content=[full_block], stop_reason=stop)
        if not body.get("stream"):
            return self.send_json(full)
        out = [sse("message_start", {"type": "message_start", "message": msg}),
               sse("content_block_start", {"type": "content_block_start", "index": 0, "content_block": block}),
               sse("content_block_delta", {"type": "content_block_delta", "index": 0, "delta": delta}),
               sse("content_block_stop", {"type": "content_block_stop", "index": 0}),
               sse("message_delta", {"type": "message_delta", "delta": {"stop_reason": stop, "stop_sequence": None},
                                     "usage": {"output_tokens": 2}}),
               sse("message_stop", {"type": "message_stop"})]
        self.send_response(200)
        self.send_header("content-type", "text/event-stream")
        self.send_header("cache-control", "no-cache")
        self.send_header("transfer-encoding", "chunked")
        self.end_headers()
        for chunk in out:
            self.wfile.write(b"%x\r\n%s\r\n" % (len(chunk), chunk))
        self.wfile.write(b"0\r\n\r\n")

    def send_json(self, obj):
        data = json.dumps(obj).encode()
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


if __name__ == "__main__":
    HTTPServer(("127.0.0.1", int(sys.argv[1])), H).serve_forever()
