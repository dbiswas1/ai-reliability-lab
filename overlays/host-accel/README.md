# Accelerated path on a Mac: run the model server on the host

**Status: written, not run (26 November 2026).**

Containers on macOS cannot use the Apple GPU in the ordinary way (Docker's documentation limits `--gpus` to Windows with WSL 2). The model server can still use it if it runs on the Mac itself, outside the cluster, with the cluster calling it.

1. Install llama.cpp on the Mac and start the server on a free port:

   ```sh
   llama-server --model models/Qwen3.5-2B-Q4_K_M.gguf --alias Qwen3.5-2B-Q4_K_M \
     --host 0.0.0.0 --port 8081 --ctx-size 4096 --parallel 2 --reasoning off --metrics
   ```

2. Point the assistant at it and stop the in-cluster model server:

   ```sh
   kubectl -n lab set env deployment/assistant MODEL_URL=http://host.docker.internal:8081
   kubectl -n lab scale deployment/chat-model --replicas=0
   ```

3. `make ask`, and compare time to first token with the CPU path.

What this teaches is small but real: the application did not change, because the model server sits behind a standard API. What it costs is also real: the model server is now outside the cluster, so the cluster's probes, limits and rollouts no longer apply to it.
