#!/usr/bin/env bash
set -euo pipefail
IMAGE="infoblox-nios-xaas-demo-backend-mvp:1.3.0"
BASE="${INFOBLOX_DEMO_RUNTIME_ROOT:-/var/lib/infoblox-nios-xaas-demo-mvp}"
# Shared by every runtime on this controller (installer and Workspace Manager): network reservation registry.
SHARED="${INFOBLOX_DEMO_SHARED_DIR:-/var/lib/infoblox-nios-xaas-demo-shared}"

fail(){ echo "ERROR: $*" >&2; exit 2; }
command -v docker >/dev/null 2>&1 || fail "Docker is required on the controller."

# One-time host bootstrap. Use sudo only for the protected /var/lib parent.
if [ ! -d "$BASE" ]; then
  echo "Preparing controller runtime directory $BASE ..."
  sudo mkdir -p "$BASE/users"
  sudo chown "$(id -u):$(id -g)" "$BASE" "$BASE/users"
  sudo chmod 700 "$BASE" "$BASE/users"
fi
[ -w "$BASE" ] || fail "$BASE is not writable by $(id -un). Ask the controller admin to chown it to the demo service account."
mkdir -p "$BASE/users"
chmod 700 "$BASE" "$BASE/users" 2>/dev/null || true
if [ ! -d "$SHARED" ]; then
  sudo mkdir -p "$SHARED" && sudo chown "$(id -u):$(id -g)" "$SHARED" && sudo chmod 700 "$SHARED"
fi
[ -w "$SHARED" ] || fail "$SHARED is not writable by $(id -un). Ask the controller admin to chown it to the demo service account."

docker info >/dev/null 2>&1 || fail "Docker daemon is unavailable to this account. Reconnect after Docker group/service access is configured."

read -r -p "SE name: " SE
# Optional: the workspace is labelled with the Infoblox account once the API key is validated.
read -r -p "Label (optional, Enter = Infoblox account name): " CUSTOMER
printf '%s\n' '1. US      (https://csp.infoblox.com)' '2. EU      (https://csp.eu.infoblox.com)' \
              '3. Sydney  (https://csp.au.infoblox.com)' '4. Stage   (https://stage.csp.infoblox.com)'
read -r -p "Portal realm [1-4]: " CHOICE
case "$CHOICE" in
  1) REALM=us;; 2) REALM=eu;; 3) REALM=au;; 4) REALM=stage;; *) fail "Invalid realm";;
esac
SAFE_SE=$(printf '%s' "$SE" | tr '[:upper:]' '[:lower:]' | sed 's/[^a-z0-9_.-]/-/g; s/^-*//; s/-*$//' | cut -c1-32)
[ -n "$SAFE_SE" ] || fail "invalid SE name"
STAMP=$(date -u +%Y%m%d-%H%M%S)
RUNTIME="${SAFE_SE}-${STAMP}-$(python3 -c 'import secrets; print(secrets.token_hex(3))')"
CONTAINER="infoblox-demo-${RUNTIME}"
WORKSPACE="${BASE}/users/${RUNTIME}"
mkdir "$WORKSPACE"
chmod 700 "$WORKSPACE"

if ! docker image inspect "$IMAGE" >/dev/null 2>&1; then
  echo "Building backend MVP image $IMAGE ..."
  docker build -t "$IMAGE" .
fi

echo "Starting isolated runtime $RUNTIME ..."
docker run -d --name "$CONTAINER" --restart unless-stopped --network host \
  --user "$(id -u):$(id -g)" -e HOME=/workspace -e INFOBLOX_DEMO_REALM="$REALM" \
  --cap-drop ALL --cap-add NET_RAW --cap-add NET_BIND_SERVICE \
  -e PYTHONUNBUFFERED=1 -e INFOBLOX_DEMO_OWNER="$SAFE_SE" -e INFOBLOX_DEMO_CUSTOMER="$CUSTOMER" \
  -e INFOBLOX_DEMO_RUNTIME_ID="$RUNTIME" -e INFOBLOX_DEMO_WORKSPACE=/workspace \
  -v "$WORKSPACE:/workspace" -v "$SHARED:/registry" -e INFOBLOX_DEMO_REGISTRY_DB=/registry/allocations.db \
  "$IMAGE" >/dev/null

cleanup_failed(){ docker logs --tail 80 "$CONTAINER" >&2 2>/dev/null || true; docker rm -f "$CONTAINER" >/dev/null 2>&1 || true; }

# Verify the bind mount before declaring the runtime usable.
if ! docker exec "$CONTAINER" sh -lc 'test -w /workspace && touch /workspace/.preflight && rm -f /workspace/.preflight'; then
  echo "ERROR: container cannot write its /workspace bind mount." >&2; cleanup_failed; exit 2
fi
if ! docker exec "$CONTAINER" demo --help >/dev/null; then
  echo "ERROR: backend CLI failed its container import smoke test." >&2; cleanup_failed; exit 2
fi
if ! docker exec "$CONTAINER" demo setup >/dev/null; then
  echo "ERROR: demo setup failed inside the isolated runtime." >&2; cleanup_failed; exit 2
fi
if ! docker exec "$CONTAINER" demo status >/dev/null 2>&1; then
  echo "NOTE: no deployment exists yet; backend runtime itself is ready."
fi

cat <<OUT

Infoblox NIOS-XaaS Demo Backend MVP
-----------------------------------
✓ Docker daemon accessible
✓ Controller runtime directory ready
✓ Isolated workspace writable
✓ Backend CLI verified
✓ Demo workspace initialized

Runtime ID : $RUNTIME
SE         : $SAFE_SE
Label      : ${CUSTOMER:-(Infoblox account name, set when the API key is validated)}
Realm      : $REALM (fixed for this runtime)
Container  : $CONTAINER
Workspace  : $WORKSPACE

Enter this isolated backend:
  docker exec -it $CONTAINER bash

Provide the Infoblox API key only inside that container/session:
  read -rsp "Infoblox API key: " INFOBLOX_API_KEY; echo; export INFOBLOX_API_KEY

Backend workflow:
  demo readiness
  demo deploy --dry-run --new
  demo deploy
  demo status
  demo traffic

Resume an interrupted deployment with: demo deploy
Do NOT use --new to resume.
Cleanup is disabled in this candidate release; ask the administrator for a reviewed cleanup.
Browser UI instead of the CLI: demo web start (reach it through SSM port forwarding).
OUT
