# Stop 02, part 1 drills: serving a model

Three comparisons and a drill, all about one box: the chat model server. Each starts with the wrong setting, asks you to predict, then shows the right one. Write your prediction down before you run the command.

The results quoted are from my run on 2 December 2026: an Apple Silicon laptop, Docker Desktop with 8 GB and 14 CPUs, the model on four CPU threads. Your timings will differ. Speed under load only means something on a GPU; on a laptop these numbers show direction.

`make load PROFILE=<name>` sends one traffic profile to the model server from inside the cluster and prints what callers saw. The profiles are short files in `traffic/`. `make model` prints what the model server says about itself: slots, context for each request, memory, restarts.

## A. The benchmark that lies

```sh
make load PROFILE=one-prompt
```

> first token   median 0.06 s   95th percentile 1.56 s
> prompt tokens 7760 read, 7278 of them from the cache (94%)

Forty requests, the same prompt each time. A first token in six hundredths of a second.

**Predict:** the support assistant sends the same system prompt every time, then different policy excerpts and a different question. What will its first token take?

```sh
make load PROFILE=support-chat
```

> first token   median 0.68 s   95th percentile 1.40 s
> prompt tokens 7779 read, 2320 of them from the cache (30%)

Eleven times longer. The model server keeps the work it did reading a prompt and reuses it when the next prompt starts the same way. A test that repeats itself measures the cache. The 95th percentile gives it away: it is the one request that arrived before anything was cached.

**Now traffic shaped like an agent's**, where every turn sends the whole conversation again with a little more on the end:

```sh
make load PROFILE=agent-loop
```

> by turn       turn: prompt tokens, from cache, first token
>               1: 814, 377, 4.07 s
>               2: 917, 810, 1.15 s
>               6: 1369, 1246, 1.38 s

The first turn waits four seconds. Every later turn is a longer prompt and waits about one, because nine tenths of it was read on the turn before. An agent's speed depends on that cache surviving from one turn to the next.

## B. Memory is the capacity

This lab came out of stop 01 with a fault I did not know was there. Start from those settings:

```sh
make memory-wrong
make model
```

> memory: working 1432 MiB, weights held in memory 1221 MiB, limit 3072 MiB

**Predict:** run the support profile, then the agent profile. What happens to those two numbers, and to the requests?

```sh
make load PROFILE=support-chat && make model
make load PROFILE=agent-loop   && make model
```

> memory: working 2739 MiB, weights held in memory 314 MiB, limit 3072 MiB
>
> requests  12 sent, 4 answered, 8 failed
> restarts: 1

After forty ordinary questions the server's working memory had almost doubled, and to make room the kernel had pushed three quarters of the model's weights back out of memory. On the next profile there was nothing left to push out, and the kernel killed the server.

The cause is a default. When this model server has to give a slot to a different prompt, it sets the old prompt's working state aside in RAM, so it can pick up from there if a later prompt starts the same way. It may keep up to 8 GiB of that unless told otherwise. The container is allowed 3. Nothing in the manifest mentions it.

**The right setting is a budget:** the weights, plus working memory at its busiest, plus a cache with a cap, all inside the limit.

```sh
make memory-right       # 4 GiB limit, prompt cache capped at 256 MiB
make load PROFILE=support-chat && make load PROFILE=agent-loop && make model
```

> memory: working 2088 MiB, weights held in memory 1228 MiB, limit 4096 MiB
> restarts: 0

I ran the same 172 requests against both. Wrong: 8 failed and one restart. Right: none.

**Then the other half: slots.** A slot is one request being served. The slots share the context.

```sh
make slots N=8 CTX=4096
make model
```

> slots 8  context for each request 512 tokens

**Predict:** which of the two profiles still works?

```sh
make load PROFILE=support-chat     # 40 answered, 0 failed
make load PROFILE=agent-loop       # 0 answered, 12 failed
```

> HTTP 400: request (810 tokens) exceeds the available context size (512 tokens), try increasing it

Short questions never noticed. Every long one failed, with a status code that blames the caller. If your alerts ignore 400s because they are "client errors", this one is invisible.

More slots are not free even when the context is raised to match. Eight callers at once:

```sh
make slots N=2 CTX=4096  && make load PROFILE=busy-chat
make slots N=8 CTX=16384 && make load PROFILE=busy-chat
```

| Slots | First token, median | Speed of each answer | Whole server |
| --- | --- | --- | --- |
| 2 | 7.98 s | 24 tokens a second | 35 tokens a second |
| 8 | 1.66 s | 7 tokens a second | 42 tokens a second |

Slots move the wait. With two, six callers queue for a first token. With eight, everyone starts at once and every answer arrives at under a third of the speed. Put it back with `make slots N=2 CTX=4096`.

## C. Arriving and leaving

A model server opens its port a fraction of a second after it starts, and answers 503 until the weights are in memory. On this laptop that takes about a second. A larger model takes longer: NVIDIA's packaged model server allows about an hour for startup by default, to cover the download and the load.

```sh
make probe-wrong        # ready means "the port is open"
make drain-off          # stop the moment Kubernetes says so
```

**Predict:** restart the model server while eight small requests a second are arriving. How many are lost, and to which of the two settings?

```sh
make restart-under-load
```

> requests  325 sent, 319 answered, 6 failed

Now fix the probe only:

```sh
make probe-right        # ready means "the model is loaded"
make restart-under-load
```

> requests  324 sent, 321 answered, 3 failed

Better, and not fixed. I had predicted the probe would be the whole story. It was not. The requests still being lost were cut off when the old pod was told to stop: Kubernetes takes a pod out of the Service and signals it to stop at the same moment, so requests already on their way arrive at a server that has gone.

```sh
make drain-on           # wait eight seconds before stopping
make restart-under-load
make restart-under-load RESTART_PROFILE=steady
```

> requests  324 sent, 324 answered, 0 failed
> requests  94 sent, 94 answered, 0 failed

**What this laptop cannot show.** With a model that loads in a second, the wrong probe cost three requests. With one that loads in minutes it would cost minutes of them, and an eight-second wait would not cover it. I could not measure that here, so I am not claiming a number for it.

## The drill: kill the model server in the middle of an answer

**Predict:** what does the person who asked receive? What does the next person receive, and for how long?

```sh
make ask Q="Explain the refund policy, the cancellation policy and the support hours in full." &
sleep 1.5; make kill-model; wait
make ask        # keep asking
```

> HTTP 500 in 3.5 s
> Internal Server Error

Then `HTTP 500 in 0.0 s` for about three seconds, and the next good answer 5.3 seconds after the kill.

Two things to notice. With one replica there is a gap however good the probes are; part 2 adds a second. And the assistant's answer to its caller is a bare 500 with no request ID and no reason. In stop 01 it learnt to say so when retrieval is down. It has not learnt that for the model server yet.

**Write the runbook entry this produced:** who is paged when the model server restarts, on what signal (restarts, requests failed, weights held in memory falling), and the first three things they check.
