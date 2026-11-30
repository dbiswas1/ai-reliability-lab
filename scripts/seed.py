#!/usr/bin/env python3
"""Run the seed questions and say which answers contain the expected facts.

A small set and a crude check: it shows direction, not measurement.
"""
import json
import pathlib
import sys
import urllib.error
import urllib.request

url = sys.argv[1]
seed = json.loads(pathlib.Path(__file__).parent.parent.joinpath("questions/seed.json").read_text())
passed = 0
for item in seed["questions"]:
    request = urllib.request.Request(
        f"{url}/v1/ask",
        data=json.dumps({"question": item["question"], "caller": "seed"}).encode(),
        headers={"content-type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=120) as reply:
            answer = json.load(reply).get("answer", "")
    except urllib.error.HTTPError as error:
        answer = f"(HTTP {error.code})"
    low = answer.lower()
    missing = [e for e in item.get("expect", []) if e.lower() not in low]
    present = [r for r in item.get("reject", []) if r.lower() in low]
    ok = not missing and not present
    passed += ok
    print(f"{'PASS' if ok else 'FAIL'}  {item['id']}")
    if not ok:
        print(f"      asked:   {item['question']}")
        print(f"      answer:  {answer}")
        if missing:
            print(f"      missing: {', '.join(missing)}")
        if present:
            print(f"      wrong:   {', '.join(present)}")
total = len(seed["questions"])
print(f"\n{passed} of {total} seed questions answered with the expected facts.")
