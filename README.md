# AI reliability lab

The hands-on project for the **AI Reliability and LLMOps** series on [biswas-ai.com](https://biswas-ai.com). You run a small support assistant on Kubernetes and make it stay up, fast and right, one stop at a time. Every stop ends by breaking something on purpose.

It is for people who are comfortable with `kubectl` and have never run a model.

**This repository is at stop 01, "The production LLM stack"** (dated 26 November 2026). Each stop of the series gets a tag; checking out a tag gives you a working system as it stood after that stop.

## What you get at stop 01

Every part of a production LLM system in its simplest working form, up from one command:

```
   question
      |
  [ gateway ]            agentgateway: the one door in
      |
  [ assistant API ]      plain Python: builds the prompt, calls the model
     /         \
[ retrieval ]  [ chat model server ]     llama.cpp, a small open model on CPU
   /      \
[ embedding      [ vector database ]     PostgreSQL with pgvector
  model server ]         ^
                         |
                  [ ingestion job ]  <-  policies/   (the path no request touches)
```

Beside it: an OpenTelemetry Collector and Jaeger, so one request can be followed across every hop.

Then two drills (`drills/01-find-the-wrong-answer.md`):

1. The assistant gives a wrong refund answer with HTTP 200. Find which component did it.
2. Take the vector database away and watch what the assistant does.

## Run it

You need Docker (give it 8 GB of memory), [kind](https://kind.sigs.k8s.io/), `kubectl`, `make`, `curl`, `openssl` and Python 3. On Windows, use WSL 2. No account, key or payment is needed. The first run downloads about 1.3 GB of model files and a few container images.

```sh
make up        # about two minutes once the downloads are done
make ask       # ask the refund question through the gateway
make trace ID=<request id from the answer>
make status    # what is running, and who owns it
make down      # delete the cluster; the model files stay in ./models
```

`make ask Q="How long is my data kept after my plan ends?"` asks something else. The trace viewer is at http://localhost:16686. If port 8080 or 16686 is taken: `make up GATEWAY_PORT=8088 TRACE_PORT=16687`.

## What I measured

On 26 November 2026, on an Apple Silicon laptop with Docker Desktop set to 8 GB and 14 CPUs, the model on CPU. These are one machine's numbers, here so you know roughly what to expect. Latency on a laptop CPU says nothing about a GPU in production.

| Thing | Result |
| --- | --- |
| `make up`, models already downloaded | 1 minute 48 seconds |
| Memory used by the whole cluster | 4.2 GB |
| The refund question, first time | 1.8 seconds, HTTP 200, and the wrong answer |
| Tokens for that question | 256 in, 41 out |
| Where the time went | gateway about 6 ms, retrieval 24 ms (embedding 11, database 8), model 1,784 ms |
| Inside the model call | 1.17 seconds before the first token, 0.6 seconds for the other 40 |
| Seed questions, healthy system | 9 of 12 with the expected facts |
| Seed questions, vector database down, answering anyway | 2 of 12, every one HTTP 200 |

## Where things are

| Path | What it is |
| --- | --- |
| `Makefile` | Every command the lab runs. Short; read it. |
| `cluster/kind.yaml` | The local cluster: one node, two ports, two mounted folders. |
| `manifests/` | One file per part, numbered in the order a request meets them. |
| `services/app/` | The application code: `assistant.py`, `retrieval.py`, `ingest.py`, about 480 lines with comments. |
| `release/` | The release manifest and the system prompt: what decides the assistant's answers apart from its code. |
| `policies/` | The documents the assistant answers from, one file per version of each policy. |
| `questions/seed.json` | Twelve questions with the facts a right answer must contain. |
| `ownership.yaml` | Who owns each part and who is paged. |
| `drills/` | The drills, and `evidence/` for what your run produced. |
| `overlays/` | Optional accelerated paths: a GPU model server, and the model server on a Mac host. |
| `cloud/` | Optional: the lab on one GPU machine in a cloud. |
| `traffic/` | Load profiles, from stop 02. |

## Tools, and why these

Chosen on 26 November 2026 against that month's sources. This area changes monthly: versions are pinned, and the pins will age.

| Part | Tool | Why | A large organisation would more likely use |
| --- | --- | --- | --- |
| Cluster | kind v0.33.0 | The same on macOS, Linux and Windows | EKS, GKE, AKS |
| Model server | llama.cpp server, pinned by image digest | `/health` returns 503 until the model is loaded; Prometheus metrics; visible request slots; the model is a file on a volume | vLLM, llm-d or KServe on GPUs; or Amazon Bedrock, Vertex AI, Azure AI Foundry |
| Chat model | Qwen3.5-2B, 4-bit quantised, 1.3 GB, Apache-2.0 | Open licence, no login, answers in under two seconds on a laptop CPU | A hosted frontier model, or a much larger open model on GPUs |
| Embedding model | bge-small-en-v1.5, 37 MB, MIT | Tiny, and a second model server shows that embedding is its own service | A hosted embedding API |
| Vector database | PostgreSQL 17 with pgvector 0.8.7 | You already know Postgres | Aurora or AlloyDB with pgvector, Azure AI Search, OpenSearch, Qdrant, Milvus |
| Gateway | agentgateway v1.7.0, standalone mode | A Linux Foundation project; small; one config file | The same on Gateway API resources, or Agent Router, LiteLLM, Kong, a cloud API gateway |
| Application | Plain Python, FastAPI | Readable; the platform is the lesson | LangGraph, LlamaIndex, Microsoft Agent Framework |
| Trace | OpenTelemetry Collector 0.166.0 and Jaeger 2.23.0 | Two small pods, a standard protocol, no account | Tempo, Langfuse, a cloud tracing service |

The checked sources are in the blog repository, in the post's `supporting/research/sources.md`.

## Stop 01 is the wrong setup on purpose

These are deliberate, and each is a later lesson. Do not copy them into anything real.

| What is wrong | Where it is put right |
| --- | --- |
| Answers carry no record of what produced them (`STAMP=off`) | Drill 1, here |
| The assistant answers anyway when retrieval fails (`RETRIEVAL_ON_FAILURE=open`) | Drill 2, here |
| The ingestion job ran once, long ago, and nobody owns it | Stop 05 |
| The system prompt tells the model to answer "confidently" and never to say it does not know | Stop 06 |
| The model server has one replica and loose probes; nothing is load-tested | Stops 02 and 03 |
| The gateway only routes: no caller identity, no limits | Stop 04 |
| The database password is in a manifest; any pod can reach any other and the internet | Stop 08 |
| There is no test that stops a bad change | Stop 07 |

## Built to be extended

Two more series, on observability and on risk and compliance, start from this lab. These connection points exist from stop 01 and later stops keep them:

- **Telemetry.** Every service emits traces in the OpenTelemetry protocol to the Collector. Replace everything after the Collector without touching a service.
- **Release manifest.** `release/manifest.yaml` and the prompt are hashed into a release ID that is stamped on every answer.
- **Audit record.** The assistant writes one JSON line per request (`make audit`): caller, outcome, release, sources. Schema version 0.
- **Ownership.** `ownership.yaml`, and the `lab/owner` label on every pod.
- **Drill evidence.** `drills/evidence/`.
- **Seed questions and traffic profiles.** `questions/` and `traffic/`.

## Limits, stated plainly

- A two-billion-parameter model on a CPU is a stand-in. It is good enough to show how the parts behave and how they fail. It is not a guide to answer quality or to latency in production.
- The seed questions are twelve, checked by matching words. They show direction.
- The GPU overlay and the AWS path are written and have not been run. Each file says so.
- The trace attributes with a `gen_ai.` prefix follow OpenTelemetry's GenAI conventions, which were still marked as in development when this was written, so the names may change. Attributes with a `lab.` prefix are this lab's own.

## Licence

Apache-2.0. The model files are downloaded from their publishers under their own licences (Apache-2.0 and MIT) and are not part of this repository.
