# Stop 02 drills, second half: changing a model server

The first half (`02-serving-a-model.md`) kept one model server standing. These four exercises change it: which weights it serves, how a new one is rolled out, and how traffic is spread once there are two.

The results quoted are from my run on 2 December 2026: an Apple Silicon laptop, Docker Desktop with 8 GB and 14 CPUs, the model on four CPU threads. One run each unless I say otherwise. Two of them did not go the way I predicted, and I've left that in.

Start from the right settings of the first half: `make memory-right probe-right drain-on stamp-on`.

## The stamp says who served the answer

```sh
make ask
```

> model     Qwen3.5-2B-Q4_K_M
> served by chat-model-7dd8c4845c-vm8wz, server build b12767-a8ad690ca

Every answer now records which model server produced it and which build that server was running. Stop 01 promised this. It matters as soon as there are two servers that might differ.

## 1. The same name on different weights

The lab has a second file of the same model, less compressed: about 8 bits a weight where the usual one has about 4. Fetch it (2 GB):

```sh
make models-alt
```

Now serve that file, and tell the server to call itself by the other file's name. This is what a wrong path in a config, or a file replaced on disk, looks like.

```sh
make use-model FILE=Qwen3.5-2B-Q8_0.gguf NAME=Qwen3.5-2B-Q4_K_M
make ask
```

**Predict:** what does the stamp say?

> HTTP 200 in 1.4 s
> model     Qwen3.5-2B-Q4_K_M

It says the 4-bit model, and the 8-bit one answered. Nothing errored. The name a server reports is a claim it makes about itself.

**The right setting checks before it serves.** With `make verify-on`, an init container works out the checksum of the file the pod is about to load and compares it, and the name, with `release/manifest.yaml`.

```sh
make use-model            # back to the honest file
make verify-on
make use-model FILE=Qwen3.5-2B-Q8_0.gguf NAME=Qwen3.5-2B-Q4_K_M
make weights
```

> chat-model-5d94b7969c-gr6jc   1/1     Running
> chat-model-6ddfcbd4f7-9l6k5   0/1     Init:Error
>
> REFUSED: the server would call itself Qwen3.5-2B-Q4_K_M, and this file is Qwen3.5-2B-Q8_0

The new server never started. And because the rollout starts a new pod before it retires an old one, the old server kept answering: `make ask` returned HTTP 200, served by the pod that had passed the check.

## 2. A smaller model

**Predict:** the 8-bit file is 2.01 GB against 1.28 GB. Which is faster, and does it answer the seed questions better?

```sh
make use-model && make seed && make load PROFILE=support-chat && make model
make use-model FILE=Qwen3.5-2B-Q8_0.gguf && make seed && make load PROFILE=support-chat && make model
```

| File | Seed questions | First token, median | Speed of each answer | Working memory |
| --- | --- | --- | --- | --- |
| 4-bit, 1.28 GB | 9 of 12 | 0.73 s | 23 tokens a second | 1,842 MiB |
| 8-bit, 2.01 GB | 8 of 12 | 0.48 s | 32 tokens a second | 2,508 MiB |

I predicted the bigger file would be slower. It was faster, by about a third, on this CPU. It used about 670 MiB more working memory, and it got one fewer seed question right, which on twelve questions checked by matching words is noise.

So on this laptop "smaller" bought memory and nothing else. On a GPU, where memory is the scarce thing, that may be exactly what you want. The point of the exercise is that you measure it on your own questions and your own hardware, and don't assume.

## 3. Rolling out

Two model servers, real questions arriving at about one a second, and a rollout part-way through.

```sh
make replicas REPLICAS=2
make rollout-wrong        # take an old server away first, then start its replacement
make restart-under-load RESTART_PROFILE=steady
make rollout-right        # start the replacement first, retire the old one when it is ready
make restart-under-load RESTART_PROFILE=steady
```

**Predict:** which one loses requests or makes callers wait?

I ran the pair twice.

| Rollout | Run | Failed | First token, median | 95th percentile |
| --- | --- | --- | --- | --- |
| Old one out first | 1 | 0 of 94 | 1.27 s | 3.87 s |
| New one in first | 1 | 4 of 96 | 4.17 s | 11.58 s |
| New one in first | 2 | 0 of 94 | 0.91 s | 3.08 s |
| Old one out first | 2 | 0 of 94 | 1.31 s | 3.15 s |

I can't tell them apart from this. In the second run the careful rollout was a little quicker and neither lost anything. In the first, the careful one was much worse and lost four requests, and I haven't found out why. The model loads in about a second, so either way the whole rollout is over in under a minute.

What I did see, in the second run, is what the careful rollout needs:

> chat-model-54c868bdf9-ms58k   1/1     Terminating
> chat-model-cbff6ff-2pcgv      0/1     Pending

Starting the new server first means having room for one more than you run. On this laptop there wasn't room, so the new pod sat in `Pending` until an old one had gone. On a GPU cluster that room is a spare GPU. If you don't have one, a rollout that insists on a spare doesn't proceed.

## 4. Spreading traffic

Four agent conversations of six turns, across two model servers.

```sh
make load PROFILE=agent-spread     # plain round robin: take the servers in turn
make load PROFILE=agent-sticky     # keep each conversation on one server
```

**Predict:** round robin sends each turn to the server that did not read the turn before it. What does that do to the first token?

| Routing | First token, median | Prompt tokens from the cache | Time for 24 turns |
| --- | --- | --- | --- |
| Round robin | 1.84 s | 68% | 36.2 s |
| Each conversation on one server | 1.30 s | 79% | 26.5 s |

Keeping a conversation where its cache is finished the same work in about a quarter less time. The load runner does the routing here, by picking a pod for each conversation. In production that job belongs to a balancer that knows about the cache, and the article names three.

## The drill: kill a model server under real traffic

```sh
make replicas REPLICAS=1 && make kill-under-load
make replicas REPLICAS=2 && make kill-under-load
```

**Predict:** how many of about ninety questions fail each time?

> requests  94 sent, 88 answered, 6 failed          (one model server)
>   first at 15.7 s, last at 20.8 s into the run
>
> requests  94 sent, 94 answered, 0 failed          (two model servers)

With one server there is a hole of about five seconds, and nothing about probes or shutdown can close it. With two, nobody noticed. One run of each: with two servers a request could still be cut off if it was on the server that died.

**Write the runbook entry this produced:** who is paged when the stamp shows a server build or a model name nobody released, and the first three things they check.
