# ---- build stage: the two capability-scoped traffic helpers (no compiler in the runtime image)
FROM python:3.11-slim AS helpers
RUN apt-get update && apt-get install -y --no-install-recommends gcc libc6-dev make && rm -rf /var/lib/apt/lists/*
COPY vendor/dras /src/dras
COPY helpers/ibdemo-dnssend /src/ibdemo-dnssend
RUN make -s -C /src/dras dras && make -s -C /src/ibdemo-dnssend

# ---- runtime
FROM python:3.11-slim
ENV PYTHONUNBUFFERED=1 PYTHONPATH=/app/backend/src INFOBLOX_DEMO_WORKSPACE=/workspace
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends iproute2 dnsutils ca-certificates libcap2-bin && rm -rf /var/lib/apt/lists/*
# The runtime runs as a non-root uid with no effective capabilities. Only these two binaries carry file
# capabilities, which the container's bounding set (--cap-add NET_RAW --cap-add NET_BIND_SERVICE) allows:
#   dras            DHCP relay simulator: binds UDP 67 (cap_net_bind_service); -I raw mode (cap_net_raw)
#   ibdemo-dnssend  spoof-mode DNS queries: one raw socket (cap_net_raw), then drops all capabilities
COPY --from=helpers /src/dras/dras /usr/local/bin/dras
COPY --from=helpers /src/ibdemo-dnssend/ibdemo-dnssend /usr/local/bin/ibdemo-dnssend
RUN chmod 0755 /usr/local/bin/dras /usr/local/bin/ibdemo-dnssend && \
    setcap cap_net_bind_service,cap_net_raw+ep /usr/local/bin/dras && \
    setcap cap_net_raw+ep /usr/local/bin/ibdemo-dnssend && \
    getcap /usr/local/bin/dras /usr/local/bin/ibdemo-dnssend
COPY backend /app/backend
COPY config /app/config
COPY data /app/data
COPY vendor /app/vendor
COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r requirements.txt && \
    printf '#!/bin/sh\nexec python -c '\''import sys; from demo_launcher import main; sys.exit(main())'\'' "$@"\n' > /usr/local/bin/demo && chmod +x /usr/local/bin/demo && \
    demo --help >/dev/null
CMD ["sleep","infinity"]
