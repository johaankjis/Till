# Source this file only in the approved ZimaOS operator shell.
# Defining the function performs no Docker or credential operations.
till_python() {
    : "${TILL_ROOT:?Set TILL_ROOT to /DATA/AppData/till-demo}"
    docker run --rm --init --network host --read-only \
        --cap-drop ALL --security-opt no-new-privileges \
        --tmpfs /tmp:rw,nosuid,nodev,noexec,size=32m \
        --mount "type=bind,src=$TILL_ROOT/state,dst=/var/lib/till" \
        --mount "type=bind,src=$TILL_ROOT/config,dst=/run/till-config,readonly" \
        --mount "type=bind,src=$TILL_ROOT/secrets,dst=/run/till-secrets,readonly" \
        --entrypoint python till6c-backend:fe29b70 "$@"
}
