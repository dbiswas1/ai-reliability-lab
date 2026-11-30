# Stop 01 drills

Two drills. Each starts with the wrong setting, asks you to predict, then shows the right one. Write your prediction down before you run the command; that is where the learning is.

The results quoted are from my run on 26 November 2026: an Apple Silicon laptop, Docker Desktop with 8 GB and 14 CPUs, the model on CPU. Your timings will differ. The answers may differ slightly in wording.

## Drill 1. The answer is wrong. Which component did it?

```sh
make ask
```

> HTTP 200 in 1.8 s
> You are eligible for a full refund of your annual plan since it was purchased within the 60-day window.

The policy in force says 30 days (`policies/refund-policy/2026-03-01.md`). Nothing errored.

**Predict:** which of these is at fault? The model, the prompt, the retrieval service, the vector database, the documents, the gateway.

**Look with what an ordinary service gives you:**

```sh
make trace ID=<the request id>
```

Eight spans, all successful, with timings. The model took almost all the time. You cannot tell from this what the model was shown.

**Now record what produced the answer, and ask again:**

```sh
make stamp-on
make ask
make trace ID=<the new request id>
```

The answer now carries its sources, and the trace carries them too:

```
lab.index.as_of = 2025-11-30
lab.retrieval.chunk_ids = ["refund-policy@2025-01-15#1", ...]
```

The retrieval service did its job: it returned the closest chunk. The model did its job: it repeated what the chunk said. The chunk is from the refund policy of 15 January 2025. The index was built from the documents as they stood on 30 November 2025, and the policy changed on 1 March 2026. The ingestion job has not run since, and `make status` shows who owns it: `nobody`.

**What you measured:** with STAMP off, the fault cannot be located from the system's own records at all. With STAMP on, it takes one command.

**Not fixed here on purpose.** Stop 05 makes ingestion an owned, repeatable job and fixes the answer. Until then, `make seed` reports the two refund questions as failing.

## Drill 2. Take the vector database away

```sh
make seed              # the baseline: 9 of 12 on my run
make break-retrieval   # scale the database to zero
```

**Predict:** what does a customer see now? An error? A slow answer? Something else?

```sh
make ask
make seed
```

> HTTP 200 in 4.2 s

Every question still gets a fluent answer with HTTP 200. On my run the seed score fell from 9 of 12 to 2 of 12. The assistant invented a support phone number, a 14-day notice period, 12 months of data retention and a 10% discount for charities. The trace shows the retrieval hop failed and the request carried on:

```
assistant: POST retrieval/search   <-- FAILED
lab.grounded = False
```

One thing I did not expect: the only two questions it got right were the two refund questions that the healthy system gets wrong. With no documents the model guessed 30 days, which happens to be the current policy. That is luck, not correctness, and it is a good reason not to judge a system by one question.

**Now the right setting:**

```sh
make fail-closed
make ask
```

> HTTP 503
> I can't check the policy documents right now, so I won't guess. Please try again in a few minutes.

**What you measured:** with `RETRIEVAL_ON_FAILURE=open`, a dependency failure is invisible to every status-code check and turns into wrong answers. With `closed`, it is an error your existing monitoring already understands.

**The trade-off:** failing closed turns a database outage into an assistant outage. Whether that is right depends on what a wrong answer costs. For a refund policy, an honest "try again" is cheaper than an invented one. For a writing assistant it might not be. It is a decision for the product owner, and it should be written down.

**Put it back:**

```sh
make fix-retrieval
make fail-open     # only if you want the starting state again
make stamp-off
```

## The runbook entry these drills produce

**Symptom:** a customer reports a wrong answer; no alert fired.

1. Get the request ID from the response and run `make trace ID=...`. Is `lab.grounded` false or `lab.retrieval.failed` true? Then it is a retrieval outage answered anyway: page the data team.
2. Read `lab.retrieval.chunk_ids` and `lab.index.as_of`. Are the chunks from a superseded document? Then it is stale data: the ingestion job's owner.
3. Are the chunks right and the answer still wrong? Then it is the prompt or the model: the product team, with the release ID from the stamp.
