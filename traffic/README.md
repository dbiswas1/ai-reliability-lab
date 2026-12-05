# Traffic profiles

A traffic profile is a small file that says what to send to the model server: the shape of the prompts, how many callers, how long an answer may be, and a seed so that a run can be repeated. `make load PROFILE=<name>` runs one and prints what callers saw.

| Profile | What it sends | Used for |
| --- | --- | --- |
| `one-prompt` | The same prompt 40 times | Showing why a benchmark that repeats itself reports a time nobody will get |
| `support-chat` | The same system prompt, then different excerpts and a different question each time | What this assistant's traffic looks like |
| `agent-loop` | Two conversations of six turns; each turn resends the whole conversation plus one more note | What an agent's traffic looks like to a model server |
| `busy-chat` | The support assistant with eight callers at once | Seeing what slots trade: waiting for the first token against the speed of each answer |
| `ticker` | Eight tiny requests a second for 40 seconds, one token each | Catching a gap of a second or two when the model server restarts |
| `steady` | About one question a second for 90 seconds, arriving at random | Counting what callers lose while the model server restarts |

Every load exercise in the series states a hypothesis, runs a profile from here, and says whether the hypothesis held. Stop 03 adds arrival patterns that ramp and burst, and a mix of callers.

The numbers mean something on a GPU and only show direction on a laptop CPU. Each drill says which.
