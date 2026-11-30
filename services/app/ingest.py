"""Ingestion job: turn the policy documents into rows the retrieval service can search.

This is the second path through the system. No customer request ever touches
it, and it decides what every answer is built from.

Each policy lives in policies/<name>/<effective-date>.md, one file per version.
The job loads the newest version of each policy that was in force on AS_OF.
AS_OF stands for "the last time this job ran". In stop 01 it is set to a date
in the past, and nobody owns running it again. That is the fault the first
drill finds. Stop 05 turns this into a job that is owned, scheduled and safe
to re-run.
"""
import datetime
import hashlib
import os
import pathlib
import sys

import httpx
import psycopg

EMBED_URL = os.environ.get("EMBED_URL", "http://embed-model:8080")
DATABASE_URL = os.environ.get("DATABASE_URL", "postgresql://lab:lab@postgres:5432/lab")
POLICY_DIR = pathlib.Path(os.environ.get("POLICY_DIR", "/policies"))
AS_OF = datetime.date.fromisoformat(os.environ["AS_OF"])
CHUNKER = "paragraph-v1"
DIMENSIONS = 384

SCHEMA = f"""
CREATE EXTENSION IF NOT EXISTS vector;
CREATE TABLE IF NOT EXISTS chunks (
    id            text PRIMARY KEY,
    doc_id        text NOT NULL,
    doc_version   date NOT NULL,
    title         text NOT NULL,
    content       text NOT NULL,
    embedding     vector({DIMENSIONS}) NOT NULL,
    index_version text NOT NULL
);
CREATE TABLE IF NOT EXISTS index_meta (
    index_version   text PRIMARY KEY,
    as_of           date NOT NULL,
    embedding_model text NOT NULL,
    chunker         text NOT NULL,
    built_at        timestamptz NOT NULL DEFAULT now()
);
"""


def versions_in_force() -> list[tuple[str, datetime.date, pathlib.Path]]:
    """The newest version of each policy dated on or before AS_OF."""
    chosen = []
    for folder in sorted(p for p in POLICY_DIR.iterdir() if p.is_dir()):
        dated = sorted(
            (datetime.date.fromisoformat(f.stem), f) for f in folder.glob("*.md")
        )
        in_force = [(d, f) for d, f in dated if d <= AS_OF]
        if in_force:
            date, path = in_force[-1]
            chosen.append((folder.name, date, path))
    return chosen


def chunk(text: str) -> tuple[str, list[str]]:
    """One chunk per paragraph. The first line of the file is the title."""
    lines = text.strip().splitlines()
    title = lines[0].lstrip("# ").strip()
    body = "\n".join(lines[1:])
    paragraphs = [" ".join(p.split()) for p in body.split("\n\n")]
    return title, [p for p in paragraphs if p]


def main() -> None:
    http = httpx.Client(timeout=30.0)
    docs = versions_in_force()
    rows, embedding_model = [], ""
    for doc_id, version, path in docs:
        title, paragraphs = chunk(path.read_text(encoding="utf-8"))
        for n, paragraph in enumerate(paragraphs, start=1):
            reply = http.post(f"{EMBED_URL}/v1/embeddings",
                              json={"input": f"{title}. {paragraph}"})
            reply.raise_for_status()
            body = reply.json()
            embedding_model = body.get("model", embedding_model)
            vector = body["data"][0]["embedding"]
            # A chunk's ID is made from what it is, so running the job twice
            # writes the same rows and never duplicates them.
            rows.append((f"{doc_id}@{version}#{n}", doc_id, version, title, paragraph,
                         "[" + ",".join(f"{x:.6f}" for x in vector) + "]"))

    fingerprint = hashlib.sha256(f"{AS_OF}|{embedding_model}|{CHUNKER}".encode()).hexdigest()[:8]
    index_version = f"idx-{AS_OF}-{fingerprint}"

    with psycopg.connect(DATABASE_URL) as conn:
        conn.execute(SCHEMA)
        conn.execute("DELETE FROM chunks")
        conn.execute("DELETE FROM index_meta")
        for row in rows:
            conn.execute(
                "INSERT INTO chunks (id, doc_id, doc_version, title, content, embedding, index_version) "
                "VALUES (%s, %s, %s, %s, %s, %s::vector, %s)",
                (*row, index_version),
            )
        conn.execute(
            "INSERT INTO index_meta (index_version, as_of, embedding_model, chunker) VALUES (%s, %s, %s, %s)",
            (index_version, AS_OF, embedding_model, CHUNKER),
        )
        conn.commit()

    print(f"index {index_version}: {len(rows)} chunks from {len(docs)} policies as of {AS_OF}")
    for doc_id, version, _ in docs:
        print(f"  {doc_id} (effective {version})")


if __name__ == "__main__":
    try:
        main()
    except Exception as error:  # the Job should fail loudly, with the reason
        print(f"ingestion failed: {error}", file=sys.stderr)
        raise
