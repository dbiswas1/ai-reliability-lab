#!/usr/bin/env python3
"""Ask the assistant one question through the gateway and print what came back."""
import json
import sys
import time
import urllib.error
import urllib.request

url, question = sys.argv[1], sys.argv[2]
request = urllib.request.Request(
    f"{url}/v1/ask",
    data=json.dumps({"question": question, "caller": "lab-reader"}).encode(),
    headers={"content-type": "application/json"},
)
started = time.monotonic()
try:
    with urllib.request.urlopen(request, timeout=120) as reply:
        status, body = reply.status, json.load(reply)
except urllib.error.HTTPError as error:
    status, raw = error.code, error.read().decode()
    try:
        body = json.loads(raw)
    except ValueError:
        body = {"error": raw}
elapsed = time.monotonic() - started

print(f"HTTP {status} in {elapsed:.1f} s")
print()
print(body.get("answer") or body.get("message") or body.get("error"))
print()
print(f"request id: {body.get('request_id', '(none)')}")
if "produced_by" in body:
    by = body["produced_by"]
    index = by.get("index") or {}
    print("produced by:")
    print(f"  release   {by['release']}")
    print(f"  model     {by['model']}")
    if by.get("served_by"):
        print(f"  served by {by['served_by']}, server build {by.get('server_build') or '?'}")
    print(f"  prompt    {by['prompt']}")
    print(f"  index     {index.get('version', '(none)')}, documents as of {index.get('as_of', '?')}")
    print(f"  grounded  {by['grounded']}")
    for source in by["sources"]:
        print(f"  source    {source['id']}  (score {source['score']})")
    print(f"  tokens    {by['tokens']['in']} in, {by['tokens']['out']} out")
    print(f"  first token after {by['time_to_first_token_s']} s")
elif status == 200:
    print("produced by: not recorded (STAMP is off)")
