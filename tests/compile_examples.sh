#!/usr/bin/env bash
# Compile every examples/*.yaml (ESP8266 and ESP32 models) against this checkout.
# Usage: compile_examples.sh [name ...]   (default: all examples)
set -euo pipefail
repo=$(cd "$(dirname "$0")/.." && pwd)
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
esphome=${ESPHOME:-esphome}
cat > "$work/secrets.yaml" <<SECRETS
wifi_ssid: ci
wifi_password: ci-password
api_key: "$(openssl rand -base64 32)"
ota_password: ci
SECRETS
if [ $# -gt 0 ]; then
    files=(); for n in "$@"; do files+=("$repo/examples/$n.yaml"); done
else
    files=("$repo"/examples/*.yaml)
fi
for f in "${files[@]}"; do
    name=$(basename "$f" .yaml)
    sed -e "s|  - source: github://Rogash1/esphome-shelly-dimmer@.*|  - source:\n      type: local\n      path: \"$repo/components\"|" \
        -e "s|^  name: shelly-dimmer.*|  name: ex-$name|" "$f" > "$work/$name.yaml"
    echo "== $name"
    (cd "$work" && "$esphome" compile "$name.yaml")
done
