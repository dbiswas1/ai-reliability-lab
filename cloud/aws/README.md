# AWS: one GPU machine

**Status: written, not run (26 November 2026).** These steps are what I expect to work from the k3s and NVIDIA documentation. If you run them, note what you had to change.

1. Request the quota if you have not: Service Quotas, EC2, "Running On-Demand G and VT instances", 4 vCPUs.
2. Create the machine:

   ```sh
   terraform init
   terraform apply -var my_ip=$(curl -s https://checkip.amazonaws.com)/32 -var key_name=<your key pair>
   ```

3. SSH in (the command is in the output) and wait for the boot script to finish: `sudo k3s kubectl get nodes` should show one node Ready.
4. Check the GPU is visible to the driver: `nvidia-smi`.
5. Install the NVIDIA device plugin, so pods can ask for `nvidia.com/gpu` (take the current manifest URL from the plugin's README):

   ```sh
   sudo k3s kubectl apply -f https://raw.githubusercontent.com/NVIDIA/k8s-device-plugin/v0.20.2/deployments/static/nvidia-device-plugin.yml
   sudo k3s kubectl describe node | grep nvidia.com/gpu
   ```

   k3s registers a runtime class named `nvidia` when it finds the NVIDIA container runtime. If the plugin pod does not start, it probably needs `runtimeClassName: nvidia`; the k3s documentation describes this.

6. Clone this repository on the machine, download the models and build the application image, then load the image into k3s:

   ```sh
   ./scripts/models.sh
   sudo docker build -t ai-lab/app:stop-01 services/app
   sudo docker save ai-lab/app:stop-01 | sudo k3s ctr images import -
   ```

7. Apply the manifests with `sudo k3s kubectl` in place of the Makefile's `kubectl --context kind-ai-lab`, in the order the Makefile's `apply` and `ingest` targets use. The model and policy folders must exist at `/models` and `/policies` on the machine, because the manifests mount those paths (link or copy them).
8. Put the GPU model server over the CPU one:

   ```sh
   sudo k3s kubectl -n lab apply -f overlays/gpu/chat-model-vllm.yaml
   ```

9. From your laptop: `./scripts/ask.py http://<machine address>:30080 "Can I get a refund on my annual plan? I bought it 40 days ago."`
10. `terraform destroy` when you are done.
