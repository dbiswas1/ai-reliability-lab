#!/usr/bin/env python3
"""Print one request, hop by hop, from the trace viewer's API.

usage: trace.py <jaeger-url> <request-id>
"""
import json
import sys
import time
import urllib.error
import urllib.request

jaeger, trace_id = sys.argv[1], sys.argv[2]

data, seen = None, -1
for _ in range(15):  # spans arrive a few seconds after the request, in batches
    try:
        with urllib.request.urlopen(f"{jaeger}/api/traces/{trace_id}", timeout=10) as reply:
            data = json.load(reply)["data"][0]
        names = {p["serviceName"] for p in data["processes"].values()}
        if len(data["spans"]) == seen and "gateway" in names:
            break  # nothing new since the last look, and the first hop is in
        seen = len(data["spans"])
    except (urllib.error.HTTPError, urllib.error.URLError, KeyError, IndexError):
        pass
    time.sleep(1)
if not data:
    sys.exit(f"no trace found for {trace_id}. Is the ID right, and is `make status` healthy?")

services = {pid: p["serviceName"] for pid, p in data["processes"].items()}
spans = sorted(data["spans"], key=lambda s: s["startTime"])
start = spans[0]["startTime"]
children: dict = {}
for span in spans:
    parent = next((r["spanID"] for r in span.get("references", []) if r["refType"] == "CHILD_OF"), None)
    children.setdefault(parent, []).append(span)
ids = {s["spanID"] for s in spans}
roots = [s for s in spans if not any(r["spanID"] in ids for r in s.get("references", []))]

SHOW = ("gen_ai.", "lab.")
HIDE = ("gen_ai.operation.name", "gen_ai.provider.name")

print(f"request {trace_id}: {len(spans)} spans, "
      f"{(max(s['startTime'] + s['duration'] for s in spans) - start) / 1000:.0f} ms end to end\n")
print(f"{'at ms':>7} {'took ms':>8}  hop")


def show(span, depth):
    tags = {t["key"]: t["value"] for t in span.get("tags", [])}
    failed = tags.get("error") or tags.get("otel.status_code") == "ERROR"
    name = f"{services[span['processID']]}: {span['operationName']}"
    print(f"{(span['startTime'] - start) / 1000:7.0f} {span['duration'] / 1000:8.0f}  "
          f"{'  ' * depth}{name}{'   <-- FAILED' if failed else ''}")
    for key in sorted(tags):
        if key.startswith(SHOW) and key not in HIDE:
            print(f"{'':17} {'  ' * depth}  {key} = {tags[key]}")
    for child in children.get(span["spanID"], []):
        show(child, depth + 1)


for root in roots:
    show(root, 0)

if not any(t["key"].startswith("lab.") for s in spans for t in s.get("tags", [])):
    print("\nThis trace has timings and nothing else, because STAMP is off.")
    print("It tells you every hop succeeded. It cannot tell you what the answer was built from.")
