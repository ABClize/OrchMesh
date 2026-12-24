"""Loopback Chat Completions meter for paid acceptance. Never log message bodies."""

import json
import secrets
import socket
import threading
from contextlib import contextmanager

import uvicorn
from fastapi import FastAPI, Request, Response
from postgres import until

from orchmesh.models import http_client
from orchmesh.providers import vendor


def emit(event, **values):
    print(event, json.dumps(values, ensure_ascii=False), flush=True)


def messages_by_source(body):
    """Classify input on the wire, ignoring the model's own new words and arguments."""
    messages = body["messages"]
    current = max(
        (i for i, m in enumerate(messages) if m["role"] == "user"), default=-1
    )
    names = {}
    for i, message in enumerate(messages):
        role = message["role"]
        content = message.get("content")
        if role in ("system", "developer"):
            yield "instructions", content
        elif i < current:
            yield "inherited", content
        elif role == "user":
            yield "prompt", content
        elif role == "assistant":
            for call in message.get("tool_calls") or []:
                names[call["id"]] = call["function"]["name"]
        elif role == "tool":
            name = names.get(message.get("tool_call_id"), "unidentified")
            yield f"tool:{name}", content


@contextmanager
def meter(settings, profile, requests):
    """Forward the original JSON and collect only local measurements."""
    service = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    token = secrets.token_urlsafe(32)

    @service.post("/v1/chat/completions")
    async def forward(request: Request):
        if request.headers.get("authorization") != f"Bearer {token}":
            return Response(status_code=403)
        raw = await request.body()
        body = json.loads(raw)
        if body.get("model") != profile.id or len(requests) >= 100:
            return Response(status_code=400)
        record = {"body": body, "usage": None, "calls": [], "model": None}
        requests.append(record)
        async with http_client(settings) as client:
            reply = await client.post(
                profile.base_url.rstrip("/") + "/chat/completions",
                content=raw,
                headers={
                    "Content-Type": "application/json",
                    "Authorization": "Bearer " + profile.api_key.get_secret_value(),
                },
            )
        if not reply.is_success:
            emit("PROVIDER_ERROR", status=reply.status_code)
            return Response(status_code=reply.status_code)
        observe(record, reply)
        return Response(
            reply.content, headers={"content-type": reply.headers["content-type"]}
        )

    def observe(record, reply):
        body = record["body"]
        packets = (
            [
                json.loads(s[5:])
                for s in reply.text.splitlines()
                if s.startswith("data:") and s[5:].strip() not in ("[DONE]", "")
            ]
            if body.get("stream")
            else [reply.json()]
        )
        calls = {}
        for packet in packets:
            for choice in packet.get("choices", []):
                message = choice.get("delta") or choice.get("message") or {}
                for i, call in enumerate(message.get("tool_calls") or []):
                    fn = call.get("function", {})
                    item = calls.setdefault(call.get("index", i), ["", ""])
                    item[0] += fn.get("name") or ""
                    item[1] += fn.get("arguments") or ""
            if packet.get("usage"):
                record["usage"] = packet["usage"]
                record["model"] = packet.get("model")
        for name, args in calls.values():
            if name == "get_task_result":
                try:
                    obj = json.loads(args)
                    if isinstance(obj, dict):
                        for key in ("offset", "limit"):
                            if type(obj.get(key)) is int:
                                name += f" {key}={obj[key]}"
                except ValueError:
                    pass
            record["calls"].append(name)

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        server = uvicorn.Server(
            uvicorn.Config(service, log_level="critical", access_log=False)
        )
        thread = threading.Thread(
            target=server.run, kwargs={"sockets": [sock]}, daemon=True
        )
        thread.start()
        try:
            until(lambda: server.started, "meter startup")
            spec = profile.model_dump(mode="json", exclude={"api_key"})
            # The loopback meter hides the original service hostname.
            spec["provider"] = vendor(profile)
            yield (
                port,
                {**spec, "base_url": f"http://127.0.0.1:{port}/v1", "api_key": token},
            )
        finally:
            server.should_exit = True
            thread.join(timeout=5)


def usage(rows):
    inputs = outputs = cached = 0
    missing = 0
    has_cache = True
    for row in rows:
        u = row["usage"]
        if not u or not u.get("prompt_tokens") or "completion_tokens" not in u:
            missing += 1
            continue
        assert u["prompt_tokens"] + u["completion_tokens"] == u["total_tokens"]
        inputs += u["prompt_tokens"]
        outputs += u["completion_tokens"]
        hit = u.get(
            "prompt_cache_hit_tokens",
            (u.get("prompt_tokens_details") or {}).get("cached_tokens"),
        )
        if hit is None:
            has_cache = False
        else:
            assert 0 <= hit <= u["prompt_tokens"]
            if u.get("prompt_cache_miss_tokens") is not None:
                assert hit + u["prompt_cache_miss_tokens"] == u["prompt_tokens"]
            cached += hit
    if missing:
        emit("INCOMPLETE", missing=missing, known_input=inputs, known_output=outputs)
        raise RuntimeError("Incomplete provider usage. Do not compare totals.")
    return dict(
        requests=len(rows),
        input=inputs,
        output=outputs,
        total=inputs + outputs,
        cached=cached if has_cache else None,
    )
