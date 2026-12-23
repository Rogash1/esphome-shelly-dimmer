"""Firmware acquisition: sources, channels, integrity, caching and policy.

Runs in-process against a synthetic manifest, synthetic official-format packages
and a fake transport that records every URL, so no network access and no
proprietary image is needed.  Gen2+ packages (LittleFS) are built with
littlefs-python, an independent implementation, when it is installed.
"""

from __future__ import annotations

import copy
import hashlib
import io
import json
import os
from pathlib import Path
import sys
import zipfile

import pytest

REPO = Path(__file__).resolve().parent.parent
COMPONENT = REPO / "components" / "shelly_dimmer"
sys.path.insert(0, str(COMPONENT))

import acquisition as A  # noqa: E402
from acquisition import transport as T  # noqa: E402


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def image(tag: str, size: int) -> bytes:
    seed = tag.encode() * (size // len(tag) + 1)
    return seed[:size]


IMG_STOCK = image("stock-1.0", 3000)
IMG_STOCK_UNKNOWN = image("stock-1.0-modified", 3000)  # reports the same version, unknown hash
IMG_R51 = image("repl-5.1", 2000)
IMG_R52 = image("repl-5.2", 2100)
IMG_R53_UNKNOWN = image("repl-5.3", 2200)
IMG_G2 = image("g2-eu", 4000)
IMG_G2US = image("g2-us", 4000)


def _entry(eid, models, family, protocol, version, img, itype, **extra):
    im = {"type": itype, "sha256": sha(img), "size": len(img), "redistributable": False}
    im.update(extra)
    return {
        "id": eid, "models": models, "family": family, "protocol": protocol, "version": version,
        "sha256": [sha(img)], "images": [im], "hardware_validation": {"validated": eid == "s1"},
        "provenance": [{"package": "APP1", "package_sha256": "0" * 64}],
    }


def gh(v):
    return {"repository": "owner/repl", "release": f"v{v}", "asset": f"repl_v{v}.bin"}


MANIFEST = {
    "schema": 3,
    "models": {
        "m1": {"coprocessor_family": "f1",
               "shelly_firmware": {"generation": "gen1", "apps": ["APP1"], "layout": "gen1-spiffs", "file": "stm.bin"}},
        "m2": {"coprocessor_family": "f2",
               "shelly_firmware": {"generation": "gen2", "apps": ["APP2"], "layout": "gen2-littlefs", "file": "lpsu.bin"}},
        "m2us": {"coprocessor_family": "f2",
                 "shelly_firmware": {"generation": "gen2", "apps": ["APP2US"], "layout": "gen2-littlefs", "file": "lpsu.bin"}},
        "nosrc": {"coprocessor_family": "f1"},
    },
    "coprocessor_firmware": [
        _entry("s1", ["m1"], "f1", "shelly-stock", "1.0", IMG_STOCK, "stock"),
        _entry("r51", ["m1"], "f1", "shelly-replacement", "5.1", IMG_R51, "replacement", github=gh("5.1")),
        _entry("r52", ["m1"], "f1", "shelly-replacement", "5.2", IMG_R52, "replacement", github=gh("5.2")),
        _entry("g2", ["m2"], "f2", "stes", "0.20", IMG_G2, "stock"),
        _entry("g2us", ["m2us"], "f2", "stes", "60.20", IMG_G2US, "stock"),
    ],
}


# -- synthetic official packages ---------------------------------------------

def spiffs_image(name: str, payload: bytes) -> bytes:
    page, block = 256, 4096
    data_pages = (len(payload) + page - 6) // (page - 5)
    blocks = 1 + (data_pages + 2) // 15 + 1
    fs = bytearray(b"\xff" * block * blocks)
    hdr = bytearray(b"\xff" * page)
    hdr[0:5] = (0x8007).to_bytes(2, "little") + (0).to_bytes(2, "little") + bytes([0xF8])
    hdr[8:12] = len(payload).to_bytes(4, "little")
    hdr[12] = 1
    hdr[13:13 + len(name) + 1] = name.encode() + b"\0"
    slots = [b * block + p * page for b in range(blocks) for p in range(1, block // page)]
    fs[slots[0]:slots[0] + page] = hdr
    for span in range(data_pages):
        chunk = payload[span * (page - 5):(span + 1) * (page - 5)]
        p = bytearray(b"\xff" * page)
        p[0:5] = (0x0007).to_bytes(2, "little") + span.to_bytes(2, "little") + bytes([0xFC])
        p[5:5 + len(chunk)] = chunk
        o = slots[1 + span]
        fs[o:o + page] = p
    return bytes(fs)


def gen1_package(img: bytes, build: str = "20230913-114008/v1.14.0-gcb84623", corrupt_fs: bool = False) -> bytes:
    fs = spiffs_image("stm.bin", img)
    man = {"name": "dimmer-l51", "version": "1.0", "build_id": build,
           "parts": {"fs": {"src": "fs.bin", "cs_sha256": sha(fs)}}}
    if corrupt_fs:
        fs = fs[:100] + b"\x00" + fs[101:]
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("dimmer-l51-1.0/manifest.json", json.dumps(man))
        z.writestr("dimmer-l51-1.0/fs.bin", fs)
    return buf.getvalue()


def gen2_package(img: bytes, name: str = "APP2", version: str = "2.2.2") -> bytes:
    littlefs = pytest.importorskip("littlefs")
    fs = littlefs.LittleFS(block_size=4096, block_count=64)
    with fs.open("lpsu.bin", "wb") as fh:
        fh.write(img)
    with fs.open("other.txt", "wb") as fh:
        fh.write(b"x" * 5000)
    raw = bytes(fs.context.buffer)
    man = {"name": name, "version": version, "build_id": f"b/{version}", "platform": "esp32c3",
           "parts": {"fs": {"src": "fs.img", "cs_sha256": sha(raw)}}}
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("manifest.json", json.dumps(man))
        z.writestr("fs.img", raw)
    return buf.getvalue()


class FakeTransport(A.Transport):
    def __init__(self, files: dict[str, bytes | Exception] | None = None) -> None:
        self.files = dict(files or {})
        self.calls: list[str] = []

    def get(self, url: str) -> bytes:
        url = T.secure_url(url)
        self.calls.append(url)
        item = self.files.get(url)
        if item is None:
            raise A.FetchError(f"404 {url}")
        if isinstance(item, Exception):
            raise item
        return item


GEN1_META = "https://api.shelly.cloud/files/firmware"
GEN1_PKG = "https://firmware.shelly.cloud/gen1/APP1.zip"
GEN1_PKG_BETA = "https://firmware.shelly.cloud/gen1/rc/APP1.zip"


def gen1_meta(stable_build="20230913-114008/v1.14.0-gcb84623", beta_build="20231107-164738/v1.14.1-rc1-g0617c15"):
    # Shelly's Gen1 API lists http:// URLs; they are fetched over https.
    return json.dumps({"isok": True, "data": {"APP1": {
        "url": "http://firmware.shelly.cloud/gen1/APP1.zip", "version": stable_build,
        "beta_url": "http://firmware.shelly.cloud/gen1/rc/APP1.zip", "beta_ver": beta_build}}}).encode()


def gen2_files(stable_img=IMG_G2, beta_img=IMG_G2, app="APP2"):
    stable, beta = gen2_package(stable_img, app, "2.2.2"), gen2_package(beta_img, app, "2.3.0-beta1")
    su = f"https://fwcdn.shelly.cloud/gen2/{app}/{sha(stable)}"
    bu = f"https://fwcdn.shelly.cloud/gen2/{app}/{sha(beta)}"
    meta = json.dumps({"stable": {"version": "2.2.2", "build_id": "b/2.2.2", "url": su},
                       "beta": {"version": "2.3.0-beta1", "build_id": "b/2.3.0-beta1", "url": bu}}).encode()
    return {f"https://updates.shelly.cloud/update/{app}": meta, su: stable, bu: beta}


def resolver(tmp_path: Path, files=None, offline=False, manifest=MANIFEST):
    t = FakeTransport(files)
    return A.Resolver(manifest, A.Cache(tmp_path / "cache"), t, offline=offline), t


def req(model="m1", type="stock", source="shelly", **kw):
    return A.Request(model=model, type=type, source=source, **kw)


# -- Shelly source ------------------------------------------------------------

def test_shelly_gen1_stable_and_beta(tmp_path):
    r, t = resolver(tmp_path, {GEN1_META: gen1_meta(), GEN1_PKG: gen1_package(IMG_STOCK),
                               GEN1_PKG_BETA: gen1_package(IMG_STOCK, "20231107-164738/v1.14.1-rc1-g0617c15")})
    res = r.resolve(req())
    assert (res.entry_id, res.version, res.data) == ("s1", "1.0", IMG_STOCK)
    assert res.hardware_validated
    assert "1.14.0" in res.origin and GEN1_PKG in t.calls  # http:// rewritten to https://
    res = r.resolve(req(channel="beta"))
    assert res.entry_id == "s1" and "1.14.1-rc1" in res.origin and GEN1_PKG_BETA in t.calls
    assert all(u.startswith("https://") for u in t.calls)


def test_shelly_gen2_stable_and_beta(tmp_path):
    r, t = resolver(tmp_path, gen2_files())
    assert r.resolve(req("m2")).entry_id == "g2"
    res = r.resolve(req("m2", channel="beta"))
    assert res.entry_id == "g2" and "2.3.0-beta1" in res.origin


def test_identical_image_in_several_packages_is_accepted_once(tmp_path):
    # A new ESP package (other build, other package hash) with a known coprocessor image
    # needs no component change; the image is cached once.
    files = {GEN1_META: gen1_meta(stable_build="20241128-085203/v1.14.1-gfb43488"),
             GEN1_PKG: gen1_package(IMG_STOCK, "20241128-085203/v1.14.1-gfb43488"),
             GEN1_PKG_BETA: gen1_package(IMG_STOCK, "20231107-164738/v1.14.1-rc1-g0617c15")}
    r, _ = resolver(tmp_path, files)
    a = r.resolve(req())
    b = r.resolve(req(channel="beta"))
    assert a.sha256 == b.sha256 == sha(IMG_STOCK)
    assert [p.name for p in (tmp_path / "cache" / "images").iterdir()] == [f"{sha(IMG_STOCK)}.bin"]


def test_unknown_image_with_known_version_is_refused(tmp_path):
    r, _ = resolver(tmp_path, {GEN1_META: gen1_meta(), GEN1_PKG: gen1_package(IMG_STOCK_UNKNOWN)})
    for request in (req(), req(version="1.0")):
        with pytest.raises(A.UnknownImageError, match="never accepted"):
            r.resolve(request)
    assert not (tmp_path / "cache" / "images").exists()  # never added to any trusted store


def test_unknown_image_hint_reports_unexpected_size(tmp_path):
    r, _ = resolver(tmp_path, {GEN1_META: gen1_meta(), GEN1_PKG: gen1_package(IMG_STOCK + b"extra")})
    with pytest.raises(A.UnknownImageError, match="differs from the expected 3000 bytes"):
        r.resolve(req(version="1.0"))


def test_version_not_offered_by_channel_is_reported(tmp_path):
    m = copy.deepcopy(MANIFEST)
    m["coprocessor_firmware"].append(_entry("s0", ["m1"], "f1", "shelly-stock", "0.9", image("old", 2999), "stock"))
    r, _ = resolver(tmp_path, {GEN1_META: gen1_meta(), GEN1_PKG: gen1_package(IMG_STOCK)}, manifest=m)
    with pytest.raises(A.VersionMismatchError, match="not available from Shelly's stable channel.*historical archive"):
        r.resolve(req(version="0.9"))


def test_unsupported_version_and_missing_channel(tmp_path):
    r, _ = resolver(tmp_path, {GEN1_META: json.dumps({"isok": True, "data": {"APP1": {
        "url": "http://firmware.shelly.cloud/gen1/APP1.zip", "version": "x/v1"}}}).encode()})
    with pytest.raises(A.AcquisitionError, match=r"1\.7 \(stock\) is not supported for m1 \(supported: 1\.0\)"):
        r.resolve(req(version="1.7"))
    with pytest.raises(A.AcquisitionError, match="offers no beta package"):
        r.resolve(req(channel="beta"))


def test_corrupted_downloads_and_archives(tmp_path):
    r, _ = resolver(tmp_path, {GEN1_META: gen1_meta(), GEN1_PKG: gen1_package(IMG_STOCK)[:500]})
    with pytest.raises(A.AcquisitionError, match="not a valid firmware package"):
        r.resolve(req())
    r, _ = resolver(tmp_path / "b", {GEN1_META: gen1_meta(), GEN1_PKG: gen1_package(IMG_STOCK, corrupt_fs=True)})
    with pytest.raises(A.AcquisitionError, match="corrupted"):
        r.resolve(req())
    r, _ = resolver(tmp_path / "c", {GEN1_META: b"<html>not json", GEN1_PKG: gen1_package(IMG_STOCK)})
    with pytest.raises(A.AcquisitionError, match="could not read firmware metadata"):
        r.resolve(req())


def test_gen2_package_checksum_mismatch(tmp_path):
    files = gen2_files()
    url = json.loads(files["https://updates.shelly.cloud/update/APP2"])["stable"]["url"]
    files[url] = gen2_package(IMG_G2, "APP2", "2.2.3")  # content differs from the hash in the URL
    r, _ = resolver(tmp_path, files)
    with pytest.raises(A.AcquisitionError, match="does not match the published"):
        r.resolve(req("m2"))


def test_wrong_hardware_variant_is_refused(tmp_path):
    files = gen2_files(stable_img=IMG_G2US)  # US coprocessor image in an EU package
    r, _ = resolver(tmp_path, files)
    with pytest.raises(A.AcquisitionError, match="for m2us, not for m2 .wrong hardware variant"):
        r.resolve(req("m2"))


def test_configured_sha256_pin_must_match(tmp_path):
    r, _ = resolver(tmp_path, {GEN1_META: gen1_meta(), GEN1_PKG: gen1_package(IMG_STOCK)})
    with pytest.raises(A.AcquisitionError, match="does not match the configured sha256"):
        r.resolve(req(sha256="ab" * 32))


# -- offline / cache ----------------------------------------------------------

def test_offline_build_from_verified_cache(tmp_path):
    files = {GEN1_META: gen1_meta(), GEN1_PKG: gen1_package(IMG_STOCK)}
    r, _ = resolver(tmp_path, files)
    r.resolve(req())
    # No network at all: an explicitly selected, verified image is served from the cache.
    off, t = resolver(tmp_path, offline=True)
    assert off.resolve(req(version="1.0")).data == IMG_STOCK
    # `latest` offline uses the cached metadata and package index.
    assert off.resolve(req()).entry_id == "s1"
    assert t.calls == []


def test_offline_without_cache_fails_clearly(tmp_path):
    r, t = resolver(tmp_path, offline=True)
    with pytest.raises(A.AcquisitionError, match="offline build"):
        r.resolve(req(version="1.0"))
    assert t.calls == []


def test_corrupted_cache_entry_is_discarded(tmp_path):
    files = {GEN1_META: gen1_meta(), GEN1_PKG: gen1_package(IMG_STOCK)}
    r, _ = resolver(tmp_path, files)
    r.resolve(req())
    (tmp_path / "cache" / "images" / f"{sha(IMG_STOCK)}.bin").write_bytes(b"tampered")
    off, _ = resolver(tmp_path, offline=True)
    with pytest.raises(A.AcquisitionError, match="offline build"):
        off.resolve(req(version="1.0"))
    assert not (tmp_path / "cache" / "images" / f"{sha(IMG_STOCK)}.bin").exists()


def test_metadata_refresh_and_stale_fallback(tmp_path):
    files = {GEN1_META: gen1_meta(), GEN1_PKG: gen1_package(IMG_STOCK)}
    r, t = resolver(tmp_path, files)
    r.resolve(req())
    r2, t2 = resolver(tmp_path, files)
    r2.resolve(req(refresh=3600))
    assert GEN1_META not in t2.calls  # fresh metadata is reused
    r3, t3 = resolver(tmp_path, {GEN1_META: A.FetchError("network down")})
    assert r3.resolve(req(refresh=0)).entry_id == "s1"  # refresh due, network down: cached copy
    assert any("cached copy" in w for w in r3.warnings)


# -- GitHub, URL, local ---------------------------------------------------------

def gh_release(tag, img, prerelease=False, digest=True):
    asset = {"name": f"repl_{tag}.bin", "browser_download_url": f"https://github.com/owner/repl/releases/download/{tag}/repl_{tag}.bin"}
    if digest:
        asset["digest"] = "sha256:" + sha(img)
    return {"tag_name": tag, "prerelease": prerelease, "draft": False, "assets": [asset]}


def gh_files(releases_imgs):
    rels = [gh_release(tag, img, pre) for tag, img, pre in releases_imgs]
    files = {"https://api.github.com/repos/owner/repl/releases": json.dumps(rels).encode()}
    for tag, img, _ in releases_imgs:
        files[f"https://github.com/owner/repl/releases/download/{tag}/repl_{tag}.bin"] = img
    return files


def test_github_latest_skips_unknown_and_prereleases(tmp_path):
    files = gh_files([("v5.4", IMG_R53_UNKNOWN, True), ("v5.3", IMG_R53_UNKNOWN, False),
                      ("v5.2", IMG_R52, False), ("v5.1", IMG_R51, False)])
    r, _ = resolver(tmp_path, files)
    res = r.resolve(req(type="replacement", source="github"))
    assert res.entry_id == "r52"
    assert any("v5.3" in w and "not in the compatibility manifest" in w for w in r.warnings)


def test_github_beta_channel_includes_prereleases(tmp_path):
    files = gh_files([("v5.2", IMG_R52, True), ("v5.1", IMG_R51, False)])
    r, _ = resolver(tmp_path, files)
    assert r.resolve(req(type="replacement", source="github")).entry_id == "r51"
    assert r.resolve(req(type="replacement", source="github", channel="beta")).entry_id == "r52"


def test_github_explicit_version_uses_manifest_release(tmp_path):
    r, t = resolver(tmp_path, gh_files([("v5.1", IMG_R51, False)]))
    assert r.resolve(req(type="replacement", source="github", version="5.1")).entry_id == "r51"
    assert t.calls == ["https://github.com/owner/repl/releases/download/v5.1/repl_v5.1.bin"]


def test_github_digest_mismatch(tmp_path):
    files = gh_files([("v5.1", IMG_R51, False)])
    files["https://github.com/owner/repl/releases/download/v5.1/repl_v5.1.bin"] = IMG_R52
    r, _ = resolver(tmp_path, files)
    with pytest.raises(A.AcquisitionError, match="published digest"):
        r.resolve(req(type="replacement", source="github"))


def test_url_source(tmp_path):
    url = "https://example.com/fw.bin"
    r, _ = resolver(tmp_path, {url: IMG_R51})
    assert r.resolve(req(type="replacement", source="url", url=url)).entry_id == "r51"
    r, _ = resolver(tmp_path / "x", {url: IMG_R53_UNKNOWN})
    with pytest.raises(A.UnknownImageError):
        r.resolve(req(type="replacement", source="url", url=url))
    with pytest.raises(A.AcquisitionError, match="only https://"):
        r.resolve(req(type="replacement", source="url", url="http://example.com/fw.bin"))


def test_local_source(tmp_path):
    p = tmp_path / "fw.bin"
    p.write_bytes(IMG_R52)
    r, t = resolver(tmp_path)
    assert r.resolve(req(type="replacement", source="local", path=p)).entry_id == "r52"
    with pytest.raises(A.VersionMismatchError):
        r.resolve(req(type="replacement", source="local", path=p, version="5.1"))
    with pytest.raises(A.AcquisitionError, match="is replacement firmware, not 'stock'"):
        r.resolve(req(type="stock", source="local", path=p))
    assert t.calls == []


@pytest.mark.parametrize(
    ("request_kw", "message"),
    [
        ({"type": "reconstructed"}, "provide only the stock"),
        ({"source": "github"}, "not distributed through GitHub"),
        ({"source": "local"}, "needs a 'path'"),
        ({"source": "url"}, "needs a 'url'"),
        ({"source": "shelly", "path": Path("x")}, "does not apply"),
        ({"source": "local", "path": Path("x"), "channel": "beta"}, "does not apply"),
        ({"model": "nosrc"}, "no official Shelly firmware source"),
        ({"channel": "nightly"}, "unknown channel"),
        ({"version": "one"}, "major.minor"),
    ],
)
def test_incompatible_combinations(tmp_path, request_kw, message):
    kw = {"model": "m1", "type": "stock", "source": "shelly", **request_kw}
    with pytest.raises(A.AcquisitionError, match=message):
        A.validate_request(A.Request(**kw), A.Manifest(MANIFEST))


# -- transport policy -----------------------------------------------------------

def test_tls_policy():
    assert T.secure_url("http://firmware.shelly.cloud/gen1/SHDM-2.zip").startswith("https://firmware.shelly.cloud/")
    with pytest.raises(A.FetchError):
        T.secure_url("http://example.com/fw.bin")
    with pytest.raises(A.FetchError):
        T.secure_url("ftp://example.com/fw.bin")
    assert T.trust_for("https://updates.shelly.cloud/update/DimmerG3") == str(T.SHELLY_ROOT_CA)
    assert T.trust_for("https://github.com/x") is True


def test_bundled_root_ca_matches_manifest_fingerprint():
    import base64

    pem = T.SHELLY_ROOT_CA.read_text()
    der = base64.b64decode("".join(pem.strip().splitlines()[1:-1]))
    manifest = json.loads((COMPONENT / "firmware_manifest.json").read_text())
    assert sha(der).upper() == manifest["sources"]["shelly"]["root_ca"]["sha256_fingerprint"]


# -- real packages (optional, local only) -------------------------------------

PACKAGES = os.environ.get("SHELLY_PACKAGES_DIR")


@pytest.mark.skipif(not PACKAGES, reason="SHELLY_PACKAGES_DIR not set")
def test_real_packages_extract_to_known_images():
    manifest = json.loads((COMPONENT / "firmware_manifest.json").read_text())
    known = {h for e in manifest["coprocessor_firmware"] for h in e["sha256"]}
    seen = 0
    for p in sorted(Path(PACKAGES).rglob("*.zip")):
        z = zipfile.ZipFile(p)
        layout, name = ("gen2-littlefs", "lpsu.bin") if "fs.img" in z.namelist() else ("gen1-spiffs", "stm.bin")
        try:
            img, _ = A.extract_coprocessor(p.read_bytes(), layout, name)
        except A.PackageError as e:
            assert "not found" in str(e)  # e.g. Pro Dimmer packages carry no coprocessor image
            continue
        assert sha(img) in known, p.name
        seen += 1
    assert seen
