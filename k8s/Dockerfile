# k3s（精簡版 Kubernetes）加上 NVIDIA 工具，讓叢集裡的容器能用 GPU
FROM rancher/k3s:v1.37.4-k3s1 AS k3s
FROM ubuntu:24.04
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates curl gpg \
 && curl -fsSL https://nvidia.github.io/libnvidia-container/gpgkey | gpg --dearmor -o /usr/share/keyrings/nvidia.gpg \
 && echo "deb [signed-by=/usr/share/keyrings/nvidia.gpg] https://nvidia.github.io/libnvidia-container/stable/deb/amd64 /" > /etc/apt/sources.list.d/nvidia.list \
 && apt-get update && apt-get install -y --no-install-recommends nvidia-container-toolkit \
 && rm -rf /var/lib/apt/lists/*
COPY --from=k3s /bin /opt/k3s-bin
RUN cp -an /opt/k3s-bin/. /bin/ && rm -rf /opt/k3s-bin
# k3d 的啟動腳本用 trap SIGTERM，Ubuntu 預設的 dash 不認得，會一直重啟
RUN ln -sf bash /bin/sh
# WSL 的 GPU 函式庫：NVIDIA 工具只會到這個資料夾找 libdxcore.so
RUN mkdir -p /usr/lib/wsl/lib && ln -s /usr/lib/x86_64-linux-gnu/libdxcore.so /usr/lib/wsl/lib/libdxcore.so
VOLUME /var/lib/kubelet /var/lib/rancher/k3s /var/lib/cni /var/log
ENV PATH="$PATH:/bin/aux" CRI_CONFIG_FILE=/var/lib/rancher/k3s/agent/etc/crictl.yaml
ENTRYPOINT ["/bin/k3s"]
CMD ["agent"]
