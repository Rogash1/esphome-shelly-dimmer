"""The firmware source examples (examples/firmware/*.yaml) are valid configurations.

CI runs them with `update: false`, so nothing is downloaded or embedded (and no
proprietary image ever reaches CI).  Set SHELLY_LIVE=1 to also run them with
`update: true` against the real servers (downloads; images stay in the local cache).
"""

from __future__ import annotations

import base64
import os
from pathlib import Path
import re

import pytest

from test_config import COMPONENTS, REPO, run

EXAMPLES = sorted((REPO / "examples" / "firmware").glob("*.yaml"))
SECRETS = (
    "wifi_ssid: t\nwifi_password: test-password\n"
    f"api_key: \"{base64.b64encode(os.urandom(32)).decode()}\"\nota_password: t\n"
)


def _prepare(tmp_path: Path, example: Path, update: bool) -> Path:
    text = example.read_text()
    text = re.sub(
        r"  - source: github://Rogash1/esphome-shelly-dimmer@\S+",
        f'  - source:\n      type: local\n      path: "{COMPONENTS.as_posix()}"',
        text,
    )
    if not update:
        text = text.replace("update: true", "update: false")
    (tmp_path / "secrets.yaml").write_text(SECRETS)
    out = tmp_path / example.name
    out.write_text(text)
    return out


@pytest.mark.parametrize("example", EXAMPLES, ids=[e.stem for e in EXAMPLES])
def test_firmware_example_is_valid(tmp_path: Path, example: Path) -> None:
    res = run(["config", str(_prepare(tmp_path, example, update=False))], tmp_path)
    assert res.returncode == 0, res.stdout + res.stderr


LIVE = [e for e in EXAMPLES if e.stem in ("shelly-stock", "github-release", "direct-url")]


@pytest.mark.skipif(not os.environ.get("SHELLY_LIVE"), reason="SHELLY_LIVE not set (downloads)")
@pytest.mark.parametrize("example", LIVE, ids=[e.stem for e in LIVE])
def test_firmware_example_live(tmp_path: Path, example: Path) -> None:
    res = run(["config", str(_prepare(tmp_path, example, update=True))], tmp_path)
    assert res.returncode == 0, res.stdout + res.stderr
    assert "Coprocessor firmware" in res.stdout + res.stderr
