# Till M13 operator helpers. Source this file only in the approved ZimaOS operator shell (root, TILL_ROOT set).
# Defining these functions performs no Docker, credential or database operation.
# The backend image follows the RUNNING source export: $TILL_ROOT/source/RUNTIME_BASE_SHA (first 7 characters),
# so after a rollback the same helper runs the restored M7D image.
till_image() {
    : "${TILL_ROOT:?Set TILL_ROOT to /DATA/AppData/till-demo}"
    local sha
    sha="$(cat "$TILL_ROOT/source/RUNTIME_BASE_SHA")" || return 1
    case "$sha" in
        [0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f]*) echo "till6c-backend:${sha:0:7}" ;;
        *) echo "till_image: unexpected RUNTIME_BASE_SHA" >&2; return 1 ;;
    esac
}
till_python() {
    : "${TILL_ROOT:?Set TILL_ROOT to /DATA/AppData/till-demo}"
    local image
    image="$(till_image)" || return 1
    docker run --rm --init --network host --read-only \
        --cap-drop ALL --security-opt no-new-privileges \
        --tmpfs /tmp:rw,nosuid,nodev,noexec,size=32m \
        --mount "type=bind,src=$TILL_ROOT/state,dst=/var/lib/till" \
        --mount "type=bind,src=$TILL_ROOT/config,dst=/run/till-config,readonly" \
        --mount "type=bind,src=$TILL_ROOT/secrets,dst=/run/till-secrets,readonly" \
        --entrypoint python "$image" "$@"
}
# Read-only operator views (local database only; no service is contacted, no secret is read).
till_merchants() { till_python -m app.live merchants --config /run/till-config/testnet-public.json; }
till_audit() { till_python -m app.live audit --config /run/till-config/testnet-public.json "$@"; }
till_readiness() { till_python -m app.live diagnose --config /run/till-config/testnet-public.json >/dev/null; }
