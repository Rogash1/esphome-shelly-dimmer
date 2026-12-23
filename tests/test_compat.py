"""Compatibility manifest: generator, generated header, provenance policy."""

from __future__ import annotations

import copy
import importlib.util
import json
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
COMPONENT = REPO / "components" / "shelly_dimmer"
spec = importlib.util.spec_from_file_location("gen_compat", REPO / "tools" / "gen_compat.py")
gen = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gen)
MANIFEST = gen.load()


def test_generated_header_is_fresh() -> None:
    assert (COMPONENT / "compat_generated.h").read_text() == gen.render(MANIFEST)


def test_every_model_has_exact_versions() -> None:
    supported = {m for m, d in MANIFEST["models"].items() if d["coprocessor_family"]}
    covered = {m for e in MANIFEST["coprocessor_firmware"] for m in e["models"]}
    assert covered == supported == {"dimmer2", "dimmer1", "dimmer_gen3", "dimmer_gen4", "dimmer_gen4_us"}
    for e in MANIFEST["coprocessor_firmware"]:
        gen.parse_version(e["version"])  # exact major.minor, no ranges or wildcards
        assert e["sha256"] and e["features"] and "validated" in e["hardware_validation"]


def test_identical_coprocessor_firmware_shares_one_definition() -> None:
    # The EU STES image ships in five Shelly ESP packages (Gen3 2.2.2 / 2.3.0-beta1, Gen4 2.2.2 /
    # 2.3.0-beta1, Gen4 Zigbee 2.2.2): one entry, packages listed as provenance only.
    eu = next(e for e in MANIFEST["coprocessor_firmware"] if e["id"] == "stes-eu-0.20")
    assert eu["models"] == ["dimmer_gen3", "dimmer_gen4"]
    assert len(eu["provenance"]) == 5
    assert len({p["esp_version"] for p in eu["provenance"]}) == 2
    us = next(e for e in MANIFEST["coprocessor_firmware"] if e["id"] == "stes-us-60.20")
    assert len(us["provenance"]) == 3


def test_esp_package_versions_are_not_runtime_criteria() -> None:
    header = (COMPONENT / "compat_generated.h").read_text()
    for e in MANIFEST["coprocessor_firmware"]:
        for p in e.get("provenance", []):
            for key in ("esp_version", "build", "package_sha256"):
                if key in p:
                    assert p[key] not in header


def _broken(mutate) -> dict:
    m = copy.deepcopy(MANIFEST)
    mutate(m)
    return m


@pytest.mark.parametrize(
    "mutate,message",
    [
        (lambda m: m["coprocessor_firmware"].append(
            dict(m["coprocessor_firmware"][1], id="dup", sha256=["a" * 64], images=[])), "ambiguous"),
        (lambda m: m["coprocessor_firmware"].append(
            dict(m["coprocessor_firmware"][0], id="same-image", version="3.112")), "already defined"),
        (lambda m: m["coprocessor_firmware"][0].update(version="3.x"), "major.minor"),
        (lambda m: m["coprocessor_firmware"][0].update(version="0.0"), "no version reply"),
        (lambda m: m["coprocessor_firmware"][5].update(models=["dimmer2"]), "does not belong"),
    ],
)
def test_generator_refuses_inconsistent_manifests(mutate, message) -> None:
    with pytest.raises(ValueError, match=message):
        gen.validate(_broken(mutate))


def test_python_side_uses_the_manifest() -> None:
    spec2 = importlib.util.spec_from_file_location("light", COMPONENT / "light.py")
    light = importlib.util.module_from_spec(spec2)
    spec2.loader.exec_module(light)
    d2 = {e["version"] for e in MANIFEST["coprocessor_firmware"] if e["protocol"] == "shelly-replacement"}
    assert set(light.KNOWN_FIRMWARE) == d2
    assert light.STOCK_FIRMWARE_VERSION == "3.111"
    assert light.D1_FIRMWARE_VERSION == "2.58"
    assert json.loads((COMPONENT / "firmware_manifest.json").read_text()) == light.MANIFEST
