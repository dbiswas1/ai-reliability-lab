# AI reliability lab, stop 02 (part 1): serving a model.
# Everything this file does is a short kubectl, kind or docker command.
# Read it; nothing is hidden.

KIND         ?= kind
CLUSTER      ?= ai-lab
KUBECTL      := kubectl --context kind-$(CLUSTER) -n lab
GATEWAY_PORT ?= 8080
TRACE_PORT   ?= 16686
GATEWAY      := http://localhost:$(GATEWAY_PORT)
TRACES       := http://localhost:$(TRACE_PORT)
IMAGE        := ai-lab/app:stop-02
Q            ?= Can I get a refund on my annual plan? I bought it 40 days ago.

.PHONY: up down status ask trace seed logs audit \
        stamp-on stamp-off break-retrieval fix-retrieval fail-closed fail-open \
        tools models cluster image apply ingest \
        load slots model memory-wrong memory-right probe-wrong probe-right drain-on drain-off \
        restart-model restart-under-load kill-model kill-under-load \
        replicas rollout-wrong rollout-right use-model models-alt verify-on verify-off weights

## up: the whole stack from nothing. About five minutes the first time.
up: tools models cluster image apply ingest
	@echo
	@echo "The stack is up."
	@echo "  ask a question:   make ask"
	@echo "  follow a request: make trace ID=<request id>"
	@echo "  trace viewer:     $(TRACES)"

## down: delete the cluster. The downloaded models stay in ./models.
down:
	$(KIND) delete cluster --name $(CLUSTER)

## tools: stop before the 1.3 GB download if something `make up` needs is missing.
tools:
	@missing=""; \
	for t in docker $(KIND) kubectl curl openssl python3; do \
	  command -v $$t >/dev/null 2>&1 || missing="$$missing $$t"; \
	done; \
	if [ -n "$$missing" ]; then \
	  echo "Not installed or not on your PATH:$$missing"; \
	  echo "  kind:    brew install kind      (or https://kind.sigs.k8s.io/docs/user/quick-start/#installation)"; \
	  echo "  kubectl: brew install kubectl   (or https://kubernetes.io/docs/tasks/tools/)"; \
	  echo "  docker:  Docker Desktop, or any Docker engine, with 8 GB of memory"; \
	  echo "If kind is somewhere else, point at it: make up KIND=/path/to/kind"; \
	  exit 1; \
	fi
	@docker info >/dev/null 2>&1 || { echo "Docker is installed but not running. Start it and run make up again."; exit 1; }

models:
	./scripts/models.sh

cluster:
	@if $(KIND) get clusters 2>/dev/null | grep -qx $(CLUSTER); then \
	  echo "cluster $(CLUSTER) already exists"; \
	else \
	  sed -e "s|CLUSTER_NAME|$(CLUSTER)|" -e "s|LAB_DIR|$(CURDIR)|g" -e "s|GATEWAY_PORT|$(GATEWAY_PORT)|" -e "s|TRACE_PORT|$(TRACE_PORT)|" \
	    cluster/kind.yaml | $(KIND) create cluster --config -; \
	fi

image:
	docker build -q -t $(IMAGE) services/app
	$(KIND) load docker-image $(IMAGE) --name $(CLUSTER)

apply:
	kubectl --context kind-$(CLUSTER) apply -f manifests/00-namespace.yaml
	$(KUBECTL) create configmap release --from-file=release/ --dry-run=client -o yaml | $(KUBECTL) apply -f -
	$(KUBECTL) apply -f manifests/10-vector-database.yaml -f manifests/20-model-servers.yaml \
	  -f manifests/30-retrieval.yaml -f manifests/40-assistant.yaml \
	  -f manifests/60-gateway.yaml -f manifests/70-telemetry.yaml
	$(KUBECTL) rollout status statefulset/postgres --timeout=180s
	$(KUBECTL) wait deployment --all --for=condition=Available --timeout=420s

ingest:
	-$(KUBECTL) delete job ingest --ignore-not-found
	$(KUBECTL) apply -f manifests/50-ingest.yaml
	$(KUBECTL) wait job/ingest --for=condition=Complete --timeout=180s
	$(KUBECTL) logs job/ingest

## status: what is running, and who owns it
status:
	$(KUBECTL) get pods -L lab/owner

## ask: one question through the gateway.  make ask Q="..."
ask:
	@./scripts/ask.py $(GATEWAY) "$(Q)"

## trace: one request, hop by hop.  make trace ID=<request id>
trace:
	@./scripts/trace.py $(TRACES) $(ID)

## seed: run the seed questions and count the answers with the expected facts
seed:
	@./scripts/seed.py $(GATEWAY)

## audit: the audit record of the most recent requests
audit:
	@$(KUBECTL) logs deployment/assistant --tail=200 | grep '"kind": "audit"' | tail -5

logs:
	$(KUBECTL) logs deployment/assistant --tail=50

# --- The two settings this stop is about ---------------------------------

# After the assistant restarts, the gateway can still send the next request to
# the old pod for about a second and get "connection refused". SETTLE waits
# that out, so that the first `make ask` after a change shows the change.
SETTLE := sleep 3

## stamp-on: record what produced each answer (model, prompt, index, chunks)
stamp-on:
	$(KUBECTL) set env deployment/assistant deployment/retrieval STAMP=on
	$(KUBECTL) rollout status deployment/assistant deployment/retrieval --timeout=120s
	@$(SETTLE)

stamp-off:
	$(KUBECTL) set env deployment/assistant deployment/retrieval STAMP=off
	$(KUBECTL) rollout status deployment/assistant deployment/retrieval --timeout=120s
	@$(SETTLE)

## break-retrieval: take the vector database away
break-retrieval:
	$(KUBECTL) scale statefulset/postgres --replicas=0
	$(KUBECTL) wait pod/postgres-0 --for=delete --timeout=60s

fix-retrieval:
	$(KUBECTL) scale statefulset/postgres --replicas=1
	$(KUBECTL) rollout status statefulset/postgres --timeout=120s

## fail-closed: when retrieval fails, refuse to answer and say why
fail-closed:
	$(KUBECTL) set env deployment/assistant RETRIEVAL_ON_FAILURE=closed
	$(KUBECTL) rollout status deployment/assistant --timeout=120s
	@$(SETTLE)

fail-open:
	$(KUBECTL) set env deployment/assistant RETRIEVAL_ON_FAILURE=open
	$(KUBECTL) rollout status deployment/assistant --timeout=120s
	@$(SETTLE)

# --- Stop 02, part 1: serving a model -------------------------------------
# See drills/02-serving-a-model.md. Each target is a kubectl command or two.

PROFILE ?= support-chat
N       ?= 2
CTX     ?= 4096

## load: send one traffic profile to the chat model server.  make load PROFILE=agent-loop
load:
	@$(KUBECTL) create configmap load --from-file=scripts/load.py --from-file=traffic/ \
	  --from-file=release/system.txt --from-file=questions/seed.json \
	  --dry-run=client -o yaml | $(KUBECTL) apply -f - >/dev/null
	@$(KUBECTL) delete job load --ignore-not-found >/dev/null
	@sed -e "s|PROFILE_FILE|$(PROFILE).yaml|" manifests/80-load.yaml | $(KUBECTL) apply -f - >/dev/null
	@$(KUBECTL) wait job/load --for=condition=Complete --timeout=600s >/dev/null || true
	@$(KUBECTL) logs job/load

## slots: how many requests the model server takes at once, and the context they share.  make slots N=8 CTX=4096
slots:
	$(KUBECTL) set env deployment/chat-model LLAMA_ARG_N_PARALLEL=$(N) LLAMA_ARG_CTX_SIZE=$(CTX)
	$(KUBECTL) rollout status deployment/chat-model --timeout=240s

## model: what the chat model server says about itself: slots, context for each, requests waiting
model:
	@$(KUBECTL) exec deployment/chat-model -- sh -c 'curl -s localhost:8080/props' | \
	  python3 -c 'import json,sys; p=json.load(sys.stdin); print("slots", p["total_slots"], " context for each request", p["default_generation_settings"]["n_ctx"], "tokens")'
	@$(KUBECTL) exec deployment/chat-model -- sh -c 'curl -s localhost:8080/metrics' | \
	  grep -E "^llamacpp:(requests_processing|requests_deferred|prompt_tokens_seconds|predicted_tokens_seconds) "
	@$(KUBECTL) exec deployment/chat-model -- sh -c 'a=$$(grep "^anon " /sys/fs/cgroup/memory.stat | cut -d" " -f2); f=$$(grep "^file " /sys/fs/cgroup/memory.stat | cut -d" " -f2); x=$$(cat /sys/fs/cgroup/memory.max); echo "memory: working $$((a/1048576)) MiB, weights held in memory $$((f/1048576)) MiB, limit $$((x/1048576)) MiB"'
	@echo "restarts: $$($(KUBECTL) get pod -l app=chat-model -o jsonpath='{.items[0].status.containerStatuses[0].restartCount}')"

## memory-wrong: as stop 01 shipped it. A 3 GiB limit, and the server's own prompt cache left at its default of 8 GiB
memory-wrong:
	$(KUBECTL) set resources deployment/chat-model --limits=cpu=4,memory=3Gi
	$(KUBECTL) set env deployment/chat-model LLAMA_ARG_CACHE_RAM-
	$(KUBECTL) rollout status deployment/chat-model --timeout=240s

## memory-right: a budget. 4 GiB for weights, working memory and a prompt cache capped at 256 MiB
memory-right:
	$(KUBECTL) set resources deployment/chat-model --limits=cpu=4,memory=4Gi
	$(KUBECTL) set env deployment/chat-model LLAMA_ARG_CACHE_RAM=256
	$(KUBECTL) rollout status deployment/chat-model --timeout=240s

## probe-wrong: ready means "the port is open"
probe-wrong:
	$(KUBECTL) patch deployment chat-model --patch-file overlays/probes/wrong.yaml
	$(KUBECTL) rollout status deployment/chat-model --timeout=240s

## probe-right: ready means "the model is loaded"
probe-right:
	$(KUBECTL) patch deployment chat-model --patch-file overlays/probes/right.yaml
	$(KUBECTL) rollout status deployment/chat-model --timeout=240s

## drain-on: wait eight seconds before stopping, so answers in flight can finish
drain-on:
	$(KUBECTL) patch deployment chat-model --patch-file overlays/probes/drain.yaml
	$(KUBECTL) rollout status deployment/chat-model --timeout=240s

## drain-off: stop the moment Kubernetes says so
drain-off:
	$(KUBECTL) patch deployment chat-model --patch-file overlays/probes/no-drain.yaml
	$(KUBECTL) rollout status deployment/chat-model --timeout=240s

## restart-model: replace the model server pod, as a config change or a node drain would
restart-model:
	$(KUBECTL) rollout restart deployment/chat-model
	$(KUBECTL) rollout status deployment/chat-model --timeout=240s

## restart-under-load: start a profile, restart the model server part-way through, count what callers lost.
##   make restart-under-load RESTART_PROFILE=ticker   eight tiny requests a second (catches a short gap)
##   make restart-under-load RESTART_PROFILE=steady   real questions, one a second
RESTART_PROFILE ?= ticker
restart-under-load:
	@$(MAKE) --no-print-directory load PROFILE=$(RESTART_PROFILE) & \
	  sleep 18; \
	  $(KUBECTL) rollout restart deployment/chat-model; \
	  wait

## kill-model: delete one model server pod with no warning
kill-model:
	$(KUBECTL) delete $$($(KUBECTL) get pods -l app=chat-model -o name | head -1) --grace-period=0 --force

## kill-under-load: real questions arriving, one model server killed 20 seconds in. Count what callers lost.
kill-under-load:
	@$(MAKE) --no-print-directory load PROFILE=steady & \
	  sleep 20; \
	  $(KUBECTL) delete $$($(KUBECTL) get pods -l app=chat-model -o name | head -1) --grace-period=0 --force; \
	  wait

# --- Stop 02, the second half: changing a model server --------------------
# See drills/02b-deploying-a-model.md.

REPLICAS ?= 2
FILE     ?= Qwen3.5-2B-Q4_K_M.gguf
NAME     ?= $(basename $(FILE))

## replicas: how many model servers.  make replicas REPLICAS=2
replicas:
	$(KUBECTL) scale deployment/chat-model --replicas=$(REPLICAS)
	$(KUBECTL) rollout status deployment/chat-model --timeout=240s

## rollout-wrong: take an old model server away before its replacement is ready
rollout-wrong:
	$(KUBECTL) patch deployment chat-model --patch-file overlays/rollout/no-surge.yaml

## rollout-right: start the replacement first, retire the old one when the new model is loaded
rollout-right:
	$(KUBECTL) patch deployment chat-model --patch-file overlays/rollout/surge.yaml

## models-alt: fetch the less compressed file of the same model (about 2 GB)
models-alt:
	./scripts/models.sh alt

# What the weight check reads: the file a model server is about to load, and
# the name it is about to give itself.
serving-config:
	@$(KUBECTL) create configmap serving --from-literal=file=/models/$(FILE) --from-literal=name=$(NAME) \
	  --dry-run=client -o yaml | $(KUBECTL) apply -f - >/dev/null
	@$(KUBECTL) create configmap verify-weights --from-file=scripts/verify-weights.sh \
	  --dry-run=client -o yaml | $(KUBECTL) apply -f - >/dev/null

## use-model: serve a different file.  make use-model FILE=Qwen3.5-2B-Q8_0.gguf
##   NAME is what the server calls itself. Leave it alone and it follows the file.
##   Set it to something else and the stamp on every answer is wrong:
##   make use-model FILE=Qwen3.5-2B-Q8_0.gguf NAME=Qwen3.5-2B-Q4_K_M
use-model: serving-config
	$(KUBECTL) set env deployment/chat-model LLAMA_ARG_MODEL=/models/$(FILE) MODEL_NAME=$(NAME)
	-$(KUBECTL) rollout status deployment/chat-model --timeout=90s

## verify-on: refuse to start a model server whose weights are not the ones the release manifest names
verify-on: serving-config
	$(KUBECTL) patch deployment chat-model --patch-file overlays/weights/verify.yaml
	-$(KUBECTL) rollout status deployment/chat-model --timeout=90s

verify-off:
	$(KUBECTL) patch deployment chat-model --patch-file overlays/weights/no-verify.yaml
	-$(KUBECTL) rollout status deployment/chat-model --timeout=90s

## weights: which model servers are running, and what the weight check said for each
weights:
	@$(KUBECTL) get pods -l app=chat-model
	@for p in $$($(KUBECTL) get pods -l app=chat-model -o name); do \
	  if $(KUBECTL) logs $$p -c verify-weights >/dev/null 2>&1; then \
	    echo; echo "weight check in $$p:"; $(KUBECTL) logs $$p -c verify-weights | sed 's/^/  /'; \
	  fi; \
	done
