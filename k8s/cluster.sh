#!/usr/bin/env bash
# 開關本機的 Kubernetes。整個叢集是一個 Docker 容器，資料放在 WSL 的硬碟（SSD），不佔 Docker 的硬碟。
#   k8s/cluster.sh up     建立叢集（第一次會建映像檔、把 vLLM 映像檔放進去）
#   k8s/cluster.sh down   刪掉叢集，保留映像檔資料，下次開比較快
#   k8s/cluster.sh purge  連資料一起刪
set -euo pipefail
cd "$(dirname "$0")"
name=llm-lab node=k3d-llm-lab-server-0 image=llm-lab-k3s:v1.37.4
vllm=vllm/vllm-openai:v0.35.0-x86_64
data=${K8S_DATA:-$HOME/.local/share/llm-lab-k3s}
export KUBECONFIG=$PWD/kubeconfig
# 檔案是容器裡的 root 建的，所以也用容器來刪
wipe() { [ ! -d "$1" ] || docker run --rm --entrypoint find -v "$1:/d" $image /d -mindepth 1 -delete; }

case ${1:-} in
up)
  docker image inspect $image >/dev/null 2>&1 || docker build -t $image .
  k3d cluster list $name >/dev/null 2>&1 && { echo "叢集已經在了"; exit 0; }
  wipe "$data/server"                        # 叢集狀態每次重來；映像檔留在 containerd 資料夾
  mkdir -p "$data/server" "$data/containerd"
  k3d cluster create $name --image $image --gpus all --no-lb --api-port 127.0.0.1:16443 \
    --port 127.0.0.1:18100:30100@server:0:direct \
    --volume "$data/server:/var/lib/rancher/k3s/server@server:0" \
    --volume "$data/containerd:/var/lib/rancher/k3s/agent/containerd@server:0" \
    --volume "$HOME/.cache/huggingface/hub:/models/hub:ro@server:0" \
    --k3s-arg '--disable=traefik,servicelb@server:0' \
    --kubeconfig-update-default=false --wait --timeout 180s
  (umask 077; k3d kubeconfig get $name > kubeconfig)
  kubectl apply -f gpu.yaml
  if ! docker exec $node ctr -n k8s.io images ls -q | grep -q "$vllm"; then
    echo "把 vLLM 映像檔放進叢集，需要幾分鐘"
    docker save $vllm | docker exec -i $node ctr -n k8s.io images import --platform linux/amd64 -
  fi
  ;;
down)  k3d cluster delete $name; rm -f kubeconfig ;;
purge) k3d cluster delete $name; rm -f kubeconfig
       wipe "$data"; rmdir "$data" ;;
*) sed -n 2,6p cluster.sh; exit 1 ;;
esac
