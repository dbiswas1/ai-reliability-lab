#!/usr/bin/env python3
"""Send one traffic profile to the chat model server and report what callers saw.

It runs inside the cluster as a Job (`make load PROFILE=...`), because the
model server has no door to the outside. It talks to the model server
directly, not through the assistant: stop 02 is about that one box.

A profile is a small file in traffic/. Three shapes:

  repeat  the same prompt every time. This is the benchmark that lies.
  chat    the same system prompt, then different policy excerpts and a
          different question each time, as the support assistant sends.
  agent   conversations that grow: every turn sends the whole history again
          plus a little more, as an agent does.

For each request it records the time to the first token, the speed after
that, how many prompt tokens the server read from its cache, and whether the
request failed. A profile has a seed, so a run can be repeated.
"""
import json
import os
import pathlib
import random
import socket
import statistics
import sys
import threading
import time

import httpx
import yaml

MODEL_URL = os.environ.get("MODEL_URL", "http://chat-model:8080")
FILES = pathlib.Path(os.environ.get("LOAD_DIR", "/load"))
POLICIES = pathlib.Path(os.environ.get("POLICIES_DIR", "/policies"))

profile = yaml.safe_load((FILES / sys.argv[1]).read_text())
rng = random.Random(profile.get("seed", 1))
SYSTEM = (FILES / "system.txt").read_text().strip()
QUESTIONS = [q["question"] for q in json.loads((FILES / "seed.json").read_text())["questions"]]
PARAGRAPHS = [
    block.strip()
    for path in sorted(POLICIES.glob("*/*.md"))
    for block in path.read_text().split("\n\n")
    if len(block.split()) > 12
]
MAX_TOKENS = profile.get("max_tokens", 48)

# route: service  send everything to the Service and let Kubernetes pick a pod (the default)
#        spread   take the pods in turn, one request each: plain round robin
#        sticky   keep each conversation on one pod, the way a cache-aware balancer would
ROUTE = profile.get("route", "service")
PODS = []
if ROUTE != "service":
    PODS = sorted({info[4][0] for info in socket.getaddrinfo("chat-model-pods", 8080, type=socket.SOCK_STREAM)})
turn_counter = [0]


def server_for(session: int) -> str:
    if ROUTE == "service" or not PODS:
        return MODEL_URL
    if ROUTE == "sticky":
        return f"http://{PODS[session % len(PODS)]}:8080"
    with lock:
        turn_counter[0] += 1
        return f"http://{PODS[turn_counter[0] % len(PODS)]}:8080"

results, lock = [], threading.Lock()
started_at = time.monotonic()


def call(messages: list[dict], label: str, base: str = MODEL_URL) -> str:
    """One streamed request. Returns the answer text, or "" if it failed."""
    record = {"label": label, "at": round(time.monotonic() - started_at, 2), "ok": False}
    sent = time.monotonic()
    first = None
    text, usage, timings = [], {}, {}
    try:
        with httpx.Client(timeout=httpx.Timeout(120.0, connect=3.0)) as http:
            payload = {"messages": messages, "temperature": 0, "max_tokens": MAX_TOKENS,
                       "stream": True, "stream_options": {"include_usage": True}}
            with http.stream("POST", f"{base}/v1/chat/completions", json=payload) as reply:
                if reply.status_code != 200:
                    body = reply.read().decode(errors="replace")
                    record["error"] = f"HTTP {reply.status_code}: {body[:120]}"
                else:
                    for line in reply.iter_lines():
                        if not line.startswith("data: ") or line == "data: [DONE]":
                            continue
                        event = json.loads(line[6:])
                        usage = event.get("usage") or usage
                        timings = event.get("timings") or timings
                        for choice in event.get("choices", []):
                            piece = (choice.get("delta") or {}).get("content")
                            if piece:
                                first = first or time.monotonic()
                                text.append(piece)
                    if first is None:
                        record["error"] = "no tokens came back"
                    else:
                        record["ok"] = True
    except httpx.HTTPError as error:
        record["error"] = f"{type(error).__name__}: {str(error)[:100]}"
    done = time.monotonic()
    if record["ok"]:
        out = usage.get("completion_tokens") or timings.get("predicted_n") or 0
        record.update({
            "ttft": first - sent,
            "total": done - sent,
            "in": usage.get("prompt_tokens") or 0,
            "cached": (usage.get("prompt_tokens_details") or {}).get("cached_tokens")
                      or timings.get("cache_n") or 0,
            "out": out,
            "speed": (out - 1) / (done - first) if out > 1 and done > first else None,
        })
    with lock:
        results.append(record)
    return "".join(text)


def chat_messages(question: str, excerpts: list[str]) -> list[dict]:
    body = "\n".join(f"[{n}] {e}" for n, e in enumerate(excerpts, start=1))
    return [{"role": "system", "content": SYSTEM},
            {"role": "user", "content": f"Policy excerpts:\n{body}\n\nQuestion: {question}"}]


def one_request(number: int) -> None:
    if profile["shape"] == "repeat":
        call(FIXED, "repeat")
    else:
        with lock:
            question, excerpts = rng.choice(QUESTIONS), rng.sample(PARAGRAPHS, 3)
        call(chat_messages(question, excerpts), "chat")


def one_session(number: int, plan: list[tuple[str, str]]) -> None:
    """An agent-shaped conversation. Every turn resends everything so far."""
    handbook = "\n\n".join(PARAGRAPHS)
    messages = [{"role": "system", "content": f"{SYSTEM}\n\nPolicy handbook:\n{handbook}"}]
    for turn, (question, note) in enumerate(plan, start=1):
        messages.append({"role": "user", "content": f"Case {number}, note {turn}: {note}\n\n{question}"})
        answer = call(messages, f"turn {turn}", server_for(number))
        messages.append({"role": "assistant", "content": answer or "(no answer)"})
        time.sleep(profile.get("pause_s", 0))


FIXED = chat_messages(QUESTIONS[0], PARAGRAPHS[:3])
threads = []

if profile["shape"] == "agent":
    for number in range(1, profile["sessions"] + 1):
        plan = [(rng.choice(QUESTIONS), rng.choice(PARAGRAPHS)) for _ in range(profile["turns"])]
        threads.append(threading.Thread(target=one_session, args=(number, plan)))
        threads[-1].start()
elif "rate" in profile:
    # Open loop: requests arrive when they arrive, whether or not the last
    # one has finished. This is how real callers behave.
    number, ends = 0, started_at + profile["duration_s"]
    while time.monotonic() < ends:
        number += 1
        threads.append(threading.Thread(target=one_request, args=(number,)))
        threads[-1].start()
        time.sleep(rng.expovariate(profile["rate"]))
else:
    # Closed loop: a fixed number of callers, each sending its next request
    # when the last one comes back.
    todo = list(range(profile["requests"]))

    def worker() -> None:
        while True:
            with lock:
                if not todo:
                    return
                number = todo.pop()
            one_request(number)

    for _ in range(profile["concurrency"]):
        threads.append(threading.Thread(target=worker))
        threads[-1].start()

for thread in threads:
    thread.join()
wall = time.monotonic() - started_at


def pct(values: list[float], q: float) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(q * len(ordered)))]


good = [r for r in results if r["ok"]]
bad = [r for r in results if not r["ok"]]
print(f"profile   {profile['name']}  ({profile['shape']}, seed {profile.get('seed', 1)})")
if ROUTE != "service":
    print(f"routing   {ROUTE} across {len(PODS)} model servers")
print(f"requests  {len(results)} sent, {len(good)} answered, {len(bad)} failed, in {wall:.1f} s")
if good:
    ttft = [r["ttft"] for r in good]
    speeds = [r["speed"] for r in good if r["speed"]]
    tokens_in, cached = sum(r["in"] for r in good), sum(r["cached"] for r in good)
    print(f"first token   median {statistics.median(ttft):.2f} s   95th percentile {pct(ttft, 0.95):.2f} s")
    if speeds:
        print(f"after that    median {statistics.median(speeds):.0f} tokens a second for each request")
    print(f"whole server  {sum(r['out'] for r in good) / wall:.0f} tokens a second written")
    print(f"prompt tokens {tokens_in} read, {cached} of them from the cache "
          f"({100 * cached / tokens_in:.0f}%)" if tokens_in else "prompt tokens not reported")
    print(f"prompt size   median {statistics.median(r['in'] for r in good):.0f} tokens, "
          f"largest {max(r['in'] for r in good)}")
if profile["shape"] == "agent" and good:
    print("by turn       turn: prompt tokens, from cache, first token")
    for turn in range(1, profile["turns"] + 1):
        rows = [r for r in good if r["label"] == f"turn {turn}"]
        if rows:
            print(f"              {turn}: {statistics.median(r['in'] for r in rows):.0f}, "
                  f"{statistics.median(r['cached'] for r in rows):.0f}, "
                  f"{statistics.median(r['ttft'] for r in rows):.2f} s")
if bad:
    kinds: dict[str, int] = {}
    for r in bad:
        kinds[r["error"]] = kinds.get(r["error"], 0) + 1
    print("failures")
    for kind, count in sorted(kinds.items(), key=lambda item: -item[1]):
        print(f"  {count:4d}  {kind}")
    print(f"  first at {min(r['at'] for r in bad):.1f} s, last at {max(r['at'] for r in bad):.1f} s into the run")
print("RESULT " + json.dumps({
    "profile": profile["name"], "sent": len(results), "ok": len(good), "failed": len(bad),
    "wall_s": round(wall, 1),
    "ttft_p50": round(statistics.median(r["ttft"] for r in good), 3) if good else None,
    "ttft_p95": round(pct([r["ttft"] for r in good], 0.95), 3) if good else None,
}))
