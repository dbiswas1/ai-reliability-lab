"""Retrieval service: turn a question into the policy excerpts closest to it.

Two hops happen in here. The question goes to the embedding model, which
returns a vector. The vector goes to PostgreSQL, which returns the nearest
chunks. Nothing in this service knows whether those chunks are still true.
"""
import os

import httpx
import psycopg
from fastapi import FastAPI, HTTPException, Request
from opentelemetry.trace import SpanKind
from pydantic import BaseModel

import telemetry

EMBED_URL = os.environ.get("EMBED_URL", "http://embed-model:8080")
DATABASE_URL = os.environ.get("DATABASE_URL", "postgresql://lab:lab@postgres:5432/lab")
# bge models expect this instruction in front of a search query, not in front
# of the documents. Ingestion and retrieval must agree on the model.
QUERY_PREFIX = "Represent this sentence for searching relevant passages: "

app = FastAPI()
tracer = telemetry.setup("retrieval")
http = httpx.Client(timeout=10.0)


class Search(BaseModel):
    query: str
    k: int = 3


def embed(text: str) -> tuple[list[float], str]:
    with tracer.start_as_current_span("embeddings embed-model", kind=SpanKind.CLIENT) as span:
        reply = http.post(
            f"{EMBED_URL}/v1/embeddings",
            json={"input": text},
            headers=telemetry.outgoing(),
        )
        reply.raise_for_status()
        body = reply.json()
        telemetry.stamp(span, {
            "gen_ai.operation.name": "embeddings",
            "gen_ai.provider.name": "llama.cpp",
            "gen_ai.request.model": body.get("model"),
            "gen_ai.usage.input_tokens": body.get("usage", {}).get("prompt_tokens"),
        })
        return body["data"][0]["embedding"], body.get("model", "")


@app.get("/healthz")
def healthz():
    return {"ok": True}


@app.post("/search")
def search(body: Search, request: Request):
    with tracer.start_as_current_span(
        "retrieval search", context=telemetry.incoming(request.headers), kind=SpanKind.SERVER
    ):
        vector, embedding_model = embed(QUERY_PREFIX + body.query)
        literal = "[" + ",".join(f"{x:.6f}" for x in vector) + "]"

        with tracer.start_as_current_span("vector-database query", kind=SpanKind.CLIENT) as span:
            try:
                with psycopg.connect(DATABASE_URL, connect_timeout=3) as conn:
                    rows = conn.execute(
                        """
                        SELECT id, doc_id, doc_version::text, title, content,
                               1 - (embedding <=> %s::vector) AS score, index_version
                        FROM chunks
                        ORDER BY embedding <=> %s::vector
                        LIMIT %s
                        """,
                        (literal, literal, body.k),
                    ).fetchall()
                    meta = conn.execute(
                        "SELECT index_version, as_of::text, embedding_model FROM index_meta "
                        "ORDER BY built_at DESC LIMIT 1"
                    ).fetchone()
            except psycopg.Error as error:
                span.record_exception(error)
                raise HTTPException(status_code=503, detail="vector database unavailable")

            chunks = [
                {"id": r[0], "doc_id": r[1], "doc_version": r[2], "title": r[3],
                 "content": r[4], "score": round(float(r[5]), 4), "index_version": r[6]}
                for r in rows
            ]
            index = {"version": meta[0], "as_of": meta[1], "embedding_model": meta[2]} if meta else {}
            telemetry.stamp(span, {
                "gen_ai.operation.name": "retrieval",
                "gen_ai.retrieval.top_k": body.k,
                "lab.retrieval.chunk_ids": [c["id"] for c in chunks],
                "lab.retrieval.scores": [c["score"] for c in chunks],
                "lab.index.version": index.get("version"),
                "lab.index.as_of": index.get("as_of"),
                "lab.index.embedding_model": index.get("embedding_model"),
                "lab.query.embedding_model": embedding_model,
            })
        return {"chunks": chunks, "index": index}
