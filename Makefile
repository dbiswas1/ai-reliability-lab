# AI reliability lab, stop 01: the production LLM stack.
# Everything this file does is a short kubectl, kind or docker command.
# Read it; nothing is hidden.

KIND         ?= kind
CLUSTER      := ai-lab
KUBECTL      := kubectl --context kind-$(CLUSTER) -n lab
GATEWAY_PORT ?= 8080
TRACE_PORT   ?= 16686
GATEWAY      := http://localhost:$(GATEWAY_PORT)
TRACES       := http://localhost:$(TRACE_PORT)
IMAGE        := ai-lab/app:stop-01
Q            ?= Can I get a refund on my annual plan? I bought it 40 days ago.

.PHONY: up down status ask trace seed logs audit \
        stamp-on stamp-off break-retrieval fix-retrieval fail-closed fail-open \
        tools models cluster image apply ingest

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
	  sed -e "s|LAB_DIR|$(CURDIR)|g" -e "s|GATEWAY_PORT|$(GATEWAY_PORT)|" -e "s|TRACE_PORT|$(TRACE_PORT)|" \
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
