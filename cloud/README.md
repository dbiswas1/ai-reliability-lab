# Running the lab on one GPU machine in a cloud

For readers who have credits and want real latency numbers. The laptop path is the default and needs none of this.

| Cloud | Files | Status on 26 November 2026 |
| --- | --- | --- |
| AWS | `aws/` | **Written, not run.** I had no account with GPU quota to test it. |
| Google Cloud | not written yet | Planned with stop 02, where GPU serving is the lesson. |
| Azure | not written yet | Planned with stop 02. |

When someone runs a path, change its status here to "run", with the date and what had to change.

## What you need to know before spending anything

- **No cloud's free tier gives you a GPU.** AWS sets the quota "Running On-Demand G and VT instances" to 0 vCPUs on a new account; you must request an increase (4 vCPUs is enough). Google Cloud's free trial cannot add GPUs or request quota until you upgrade to a paid account. Azure's free trial is not eligible for quota increases.
- **Cost.** One NVIDIA T4 machine was about $0.53 an hour on demand on AWS (g4dn.xlarge, us-east-1) and on Azure (Standard_NC4as_T4_v3, East US) when I checked the providers' price data on 26 November 2026. Check today's price yourself. A two-hour session is about a dollar, plus a little for disk.
- **Tear it down.** `terraform destroy` in the same folder. Nothing here stops the machine for you. A GPU left running for a month costs several hundred dollars.

## The shape of the path

It is the same on every cloud, which is why each cloud needs only a short file:

1. One GPU virtual machine, with a public address and SSH open to your IP only.
2. k3s, a single-binary Kubernetes, with the NVIDIA container runtime, and the NVIDIA device plugin so that `nvidia.com/gpu` can be requested by a pod.
3. This repository cloned on the machine, the same manifests applied, and `overlays/gpu/chat-model-vllm.yaml` applied over the CPU model server.

The differences from the laptop path are the cluster (k3s, not kind), how the application image gets into it (`k3s ctr images import`, not `kind load`), and the model server (vLLM on a GPU, not llama.cpp on CPUs). `aws/README.md` lists the commands.

## What an enterprise would do instead

A managed Kubernetes service with GPU node pools (EKS, GKE, AKS), or no model server at all and a managed model API (Amazon Bedrock, Vertex AI, Azure AI Foundry). The lesson for each stop has a column for these.
