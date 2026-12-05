"""Assistant API: the application in the middle of the stack.

For one question it does four things: asks the retrieval service for policy
excerpts, puts them into a prompt, sends the prompt to the model server, and
returns the answer. It is deliberately plain code with no framework, so each
hop can be read.

Two settings exist to be set wrongly first (see the README drills):

  STAMP=off|on                 whether a request records what produced the answer
  RETRIEVAL_ON_FAILURE=open|closed
                               open: answer anyway when retrieval fails
                               closed: refuse, and say why
"""
import hashlib
import json
import os
import sys
import time

import httpx
import yaml
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from opentelemetry.trace import SpanKind, Status, StatusCode
from pydantic import BaseModel

import telemetry

RETRIEVAL_URL = os.environ.get("RETRIEVAL_URL", "http://retrieval:8000")
MODEL_URL = os.environ.get("MODEL_URL", "http://chat-model:8080")
RELEASE_DIR = os.environ.get("RELEASE_DIR", "/release")
ON_FAILURE = os.environ.get("RETRIEVAL_ON_FAILURE", "open").lower()

# The release manifest is the list of things that decide what this assistant
# says, apart from its code: the model, the prompt, the index and the settings.
with open(f"{RELEASE_DIR}/manifest.yaml", encoding="utf-8") as handle:
    MANIFEST_TEXT = handle.read()
MANIFEST = yaml.safe_load(MANIFEST_TEXT)
with open(f"{RELEASE_DIR}/system.txt", encoding="utf-8") as handle:
    SYSTEM_PROMPT = handle.read().strip()
SETTINGS = MANIFEST["settings"]
PROMPT_SHA = hashlib.sha256(SYSTEM_PROMPT.encode()).hexdigest()[:12]
RELEASE_ID = hashlib.sha256((MANIFEST_TEXT + SYSTEM_PROMPT).encode()).hexdigest()[:12]

app = FastAPI()
tracer = telemetry.setup("assistant")
http = httpx.Client(timeout=httpx.Timeout(60.0, connect=3.0))


class Ask(BaseModel):
    question: str
    caller: str = "anonymous"


def retrieve(question: str) -> tuple[list[dict], dict, str | None]:
    """Returns (chunks, index, error). An error means retrieval did not work."""
    with tracer.start_as_current_span("POST retrieval/search", kind=SpanKind.CLIENT) as span:
        try:
            reply = http.post(
                f"{RETRIEVAL_URL}/search",
                json={"query": question, "k": SETTINGS["top_k"]},
                headers=telemetry.outgoing(),
                timeout=8.0,
            )
            reply.raise_for_status()
            body = reply.json()
            return body["chunks"], body.get("index", {}), None
        except (httpx.HTTPError, KeyError) as error:
            span.set_status(Status(StatusCode.ERROR, str(error)))
            return [], {}, f"{type(error).__name__}: {error}"


def build_messages(question: str, chunks: list[dict]) -> list[dict]:
    excerpts = "\n".join(
        f"[{n}] {c['title']} (effective {c['doc_version']}). {c['content']}"
        for n, c in enumerate(chunks, start=1)
    )
    user = f"Policy excerpts:\n{excerpts}\n\nQuestion: {question}"
    return [{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": user}]


def generate(messages: list[dict]) -> dict:
    """Calls the model server and streams the answer back.

    Streaming is what lets us time the first token separately from the rest.
    """
    with tracer.start_as_current_span("chat chat-model", kind=SpanKind.CLIENT) as span:
        started = time.monotonic()
        first_token_at = None
        text, usage, model, finish, build = [], {}, None, None, None
        payload = {
            "messages": messages,
            "temperature": SETTINGS["temperature"],
            "max_tokens": SETTINGS["max_tokens"],
            "stream": True,
            "stream_options": {"include_usage": True},
        }
        with http.stream("POST", f"{MODEL_URL}/v1/chat/completions", json=payload,
                         headers=telemetry.outgoing()) as reply:
            reply.raise_for_status()
            for line in reply.iter_lines():
                if not line.startswith("data: ") or line == "data: [DONE]":
                    continue
                event = json.loads(line[6:])
                model = event.get("model", model)
                build = event.get("system_fingerprint", build)
                if event.get("usage"):
                    usage = event["usage"]
                for choice in event.get("choices", []):
                    piece = (choice.get("delta") or {}).get("content")
                    if piece:
                        if first_token_at is None:
                            first_token_at = time.monotonic()
                        text.append(piece)
                    finish = choice.get("finish_reason") or finish
        ended = time.monotonic()
        # The model server reports itself as "<model>@<pod>" (see the manifest).
        name, _, served_by = (model or "").partition("@")
        result = {
            "text": "".join(text).strip(),
            "model": name or model,
            "served_by": served_by or None,
            "server_build": build,
            "finish_reason": finish,
            "input_tokens": usage.get("prompt_tokens"),
            "output_tokens": usage.get("completion_tokens"),
            "cached_input_tokens": (usage.get("prompt_tokens_details") or {}).get("cached_tokens"),
            "time_to_first_token_s": round((first_token_at or ended) - started, 3),
            "generation_s": round(ended - (first_token_at or ended), 3),
        }
        telemetry.stamp(span, {
            "gen_ai.operation.name": "chat",
            "gen_ai.provider.name": "llama.cpp",
            "gen_ai.request.model": MANIFEST["model"]["name"],
            "gen_ai.response.model": result["model"],
            "gen_ai.request.temperature": float(SETTINGS["temperature"]),
            "gen_ai.request.max_tokens": SETTINGS["max_tokens"],
            "gen_ai.response.finish_reasons": [result["finish_reason"] or "unknown"],
            "gen_ai.usage.input_tokens": result["input_tokens"],
            "gen_ai.usage.output_tokens": result["output_tokens"],
            "gen_ai.usage.cache_read.input_tokens": result["cached_input_tokens"],
            "gen_ai.response.time_to_first_chunk": result["time_to_first_token_s"],
            "gen_ai.prompt.name": MANIFEST["prompt"]["name"],
            "gen_ai.prompt.version": str(MANIFEST["prompt"]["version"]),
            "lab.prompt.sha256": PROMPT_SHA,
            "lab.model.served_by": result["served_by"],
            "lab.model.server_build": result["server_build"],
        })
        return result


def audit(record: dict) -> None:
    """One line per request, on standard output. Schema version 0.

    The risk and compliance series will map these records to controls. In
    this stop the record only has to exist and to be complete when STAMP=on.
    """
    print(json.dumps({"kind": "audit", "schema": 0, **record}), file=sys.stdout, flush=True)


@app.get("/healthz")
def healthz():
    return {"ok": True, "release": RELEASE_ID}


@app.post("/v1/ask")
def ask(body: Ask, request: Request):
    with tracer.start_as_current_span(
        "assistant ask", context=telemetry.incoming(request.headers), kind=SpanKind.SERVER
    ) as span:
        request_id = telemetry.trace_id(span)
        chunks, index, retrieval_error = retrieve(body.question)

        if retrieval_error and ON_FAILURE == "closed":
            span.set_status(Status(StatusCode.ERROR, "retrieval failed; refused to answer"))
            telemetry.stamp(span, {"lab.retrieval.failed": True, "lab.retrieval.on_failure": ON_FAILURE})
            audit({"request_id": request_id, "caller": body.caller, "outcome": "refused",
                   "reason": "retrieval_failed"})
            return JSONResponse(status_code=503, content={
                "request_id": request_id,
                "error": "retrieval_unavailable",
                "message": "I can't check the policy documents right now, so I won't guess. "
                           "Please try again in a few minutes.",
            })

        result = generate(build_messages(body.question, chunks))

        telemetry.stamp(span, {
            "lab.release.id": RELEASE_ID,
            "lab.release.name": MANIFEST["release"],
            "lab.retrieval.failed": bool(retrieval_error),
            "lab.retrieval.on_failure": ON_FAILURE,
            "lab.grounded": bool(chunks),
        })
        response = {"request_id": request_id, "answer": result["text"]}
        record = {"request_id": request_id, "caller": body.caller, "outcome": "answered"}
        if telemetry.stamping():
            produced_by = {
                "release": RELEASE_ID,
                "model": result["model"],
                "served_by": result["served_by"],
                "server_build": result["server_build"],
                "prompt": f"{MANIFEST['prompt']['name']}@{MANIFEST['prompt']['version']} ({PROMPT_SHA})",
                "index": index,
                "sources": [{"id": c["id"], "effective": c["doc_version"], "score": c["score"]}
                            for c in chunks],
                "grounded": bool(chunks),
                "tokens": {"in": result["input_tokens"], "out": result["output_tokens"]},
                "time_to_first_token_s": result["time_to_first_token_s"],
            }
            response["produced_by"] = produced_by
            record.update(produced_by)
        audit(record)
        return response
