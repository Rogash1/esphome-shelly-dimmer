#!/usr/bin/env bash
# Compile every examples/*.yaml for the ESP8266 against this checkout.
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
for f in "$repo"/examples/*.yaml; do
    name=$(basename "$f" .yaml)
    sed -e "s|  - source: github://Rogash1/esphome-shelly-dimmer@.*|  - source:\n      type: local\n      path: \"$repo/components\"|" \
        -e "s|name: shelly-dimmer-2|name: ex-$name|" "$f" > "$work/$name.yaml"
    echo "== $name"
    (cd "$work" && "$esphome" compile "$name.yaml")
done
