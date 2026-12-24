"""Firmware acquisition policy: obtain a coprocessor image from a source and
accept it only if it is a known image of the compatibility manifest.

The SHA-256 of the extracted coprocessor image is the authoritative identifier.
An image is accepted when its hash and size are listed in the manifest for the
configured model and firmware type, wherever it came from (Shelly server,
local file, GitHub release, URL) and whichever ESP package carried it.  An
unknown image is refused even if it reports a supported version number, and a
newly seen hash is never added to the manifest automatically.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json
import logging
from pathlib import Path
import re

from .cache import Cache
from .packages import PackageError, extract_coprocessor
from .transport import FetchError, Transport, secure_url

_LOGGER = logging.getLogger(__name__)

SOURCES = ("shelly", "local", "github", "url")
CHANNELS = ("stable", "beta")
LATEST = "latest"
GEN1_METADATA = "https://api.shelly.cloud/files/firmware"
GEN2_METADATA = "https://updates.shelly.cloud/update/{app}"
GITHUB_RELEASES = "https://api.github.com/repos/{repository}/releases"
GITHUB_DOWNLOAD = "https://github.com/{repository}/releases/download/{release}/{asset}"


class AcquisitionError(Exception):
    """Firmware could not be obtained or verified; the build must stop."""


class UnknownImageError(AcquisitionError):
    """The image is not in the compatibility manifest."""


class VersionMismatchError(AcquisitionError):
    """A known image, but not the requested version."""


@dataclass(frozen=True)
class Request:
    model: str
    type: str
    source: str
    version: str = LATEST
    channel: str = "stable"
    path: Path | None = None
    url: str | None = None
    repository: str | None = None
    release: str | None = None
    asset: str | None = None
    sha256: str | None = None  # optional pin; must agree with the manifest
    refresh: float = 86400.0


@dataclass(frozen=True)
class Resolved:
    entry_id: str
    version: str
    type: str
    sha256: str
    size: int
    data: bytes = field(repr=False)
    origin: str
    hardware_validated: bool


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class Manifest:
    def __init__(self, manifest: dict) -> None:
        self.m = manifest

    def model(self, model: str) -> dict:
        try:
            return self.m["models"][model]
        except KeyError as e:
            raise AcquisitionError(f"unknown model {model}") from e

    def entries(self, model: str, fw_type: str) -> list[dict]:
        return [
            e
            for e in self.m["coprocessor_firmware"]
            if model in e["models"] and any(i["type"] == fw_type for i in e["images"])
        ]

    def entry_for_version(
        self, model: str, fw_type: str, version: str
    ) -> tuple[dict, dict]:
        for e in self.entries(model, fw_type):
            if e["version"] == version:
                return e, next(i for i in e["images"] if i["type"] == fw_type)
        supported = (
            ", ".join(e["version"] for e in self.entries(model, fw_type)) or "none"
        )
        raise AcquisitionError(
            f"Coprocessor firmware {version} ({fw_type}) is not supported for {model} "
            f"(supported: {supported})"
        )

    def find(self, sha256: str) -> list[tuple[dict, dict]]:
        return [
            (e, i)
            for e in self.m["coprocessor_firmware"]
            for i in e["images"]
            if i["sha256"] == sha256
        ]

    def github_defaults(self, model: str, fw_type: str) -> dict:
        repos = {
            (
                i["github"]["repository"],
                i["github"]["asset"].replace(i["github"]["release"], "{release}"),
            )
            for e in self.entries(model, fw_type)
            for i in e["images"]
            if i["type"] == fw_type and "github" in i
        }
        if len(repos) == 1:
            repo, template = repos.pop()
            return {"repository": repo, "asset": template}
        return {}


def validate_request(req: Request, manifest: Manifest) -> None:
    """Reject incompatible combinations (also when update is false)."""
    if req.source not in SOURCES:
        raise AcquisitionError(f"unknown firmware source {req.source!r}")
    if req.channel not in CHANNELS:
        raise AcquisitionError(f"unknown channel {req.channel!r} (stable or beta)")
    if req.version != LATEST and not re.fullmatch(r"\d+\.\d+", req.version):
        raise AcquisitionError(
            f"version must be 'major.minor' or 'latest', not {req.version!r}"
        )
    allowed = {
        "shelly": {"channel"},
        "local": {"path"},
        "github": {"repository", "release", "asset", "channel"},
        "url": {"url"},
    }[req.source]
    for key in ("path", "url", "repository", "release", "asset"):
        if getattr(req, key) is not None and key not in allowed:
            raise AcquisitionError(f"'{key}' does not apply to 'source: {req.source}'")
    if req.channel != "stable" and "channel" not in allowed:
        raise AcquisitionError(f"'channel' does not apply to 'source: {req.source}'")
    if req.source == "local" and req.path is None:
        raise AcquisitionError("'source: local' needs a 'path'")
    if req.source == "url" and not req.url:
        raise AcquisitionError("'source: url' needs a 'url'")
    if req.source == "shelly":
        if req.type != "stock":
            raise AcquisitionError(
                f"Shelly's servers provide only the stock coprocessor firmware, not '{req.type}'"
            )
        if "shelly_firmware" not in manifest.model(req.model):
            raise AcquisitionError(
                f"no official Shelly firmware source is known for {req.model}"
            )
    if req.source == "github" and req.type == "stock":
        raise AcquisitionError(
            "the proprietary stock firmware is not distributed through GitHub; use 'source: shelly' or 'local'"
        )
    if req.url:
        try:
            secure_url(req.url)
        except FetchError as e:
            raise AcquisitionError(str(e)) from e
    if not manifest.entries(req.model, req.type):
        raise AcquisitionError(
            f"no '{req.type}' coprocessor firmware is supported for {req.model}"
        )
    if req.version != LATEST:
        manifest.entry_for_version(req.model, req.type, req.version)


class Resolver:
    def __init__(
        self,
        manifest: dict,
        cache: Cache,
        transport: Transport,
        offline: bool = False,
    ) -> None:
        self.manifest = Manifest(manifest)
        self.cache = cache
        self.transport = transport
        self.offline = offline
        self.warnings: list[str] = []

    # -- helpers --------------------------------------------------------
    def _warn(self, text: str) -> None:
        self.warnings.append(text)
        _LOGGER.warning(text)

    def _get(self, url: str) -> bytes:
        if self.offline:
            raise AcquisitionError(
                f"offline build: {url} is needed but not in the cache"
            )
        try:
            return self.transport.get(url)
        except FetchError as e:
            raise AcquisitionError(str(e)) from e

    def _metadata(self, name: str, url: str, refresh: float) -> object:
        """JSON metadata, cached for `refresh` seconds; stale copies only on network failure."""
        cached = self.cache.get_json("metadata", name)
        if cached is not None and cached[1] <= refresh:
            return cached[0]
        if self.offline:
            if cached is not None:
                self._warn(
                    f"offline build: using cached {name} metadata ({cached[1] / 3600:.0f} h old)"
                )
                return cached[0]
            raise AcquisitionError(f"offline build: no cached {name} metadata")
        try:
            data = json.loads(self.transport.get(url))
        except (FetchError, ValueError) as e:
            if cached is not None:
                self._warn(
                    f"could not refresh {name} metadata ({e}); using the cached copy"
                )
                return cached[0]
            raise AcquisitionError(
                f"could not read firmware metadata from {url}: {e}"
            ) from e
        self.cache.put_json("metadata", name, data)
        return data

    def verify(
        self,
        req: Request,
        data: bytes,
        origin: str,
        expected: tuple[dict, dict] | None = None,
        unavailable: str | None = None,
    ) -> Resolved:
        """Accept `data` only as a known image of the manifest for this model and type."""
        sha = _sha(data)
        if req.sha256 and req.sha256.lower() != sha:
            raise AcquisitionError(
                f"{origin}: SHA-256 {sha} does not match the configured sha256 {req.sha256.lower()}"
            )
        hits = self.manifest.find(sha)
        if not hits:
            hint = ""
            if expected is not None and len(data) != expected[1]["size"]:
                hint = f" Its size ({len(data)} bytes) differs from the expected {expected[1]['size']} bytes."
            raise UnknownImageError(
                f"{origin}: the coprocessor image (SHA-256 {sha}, {len(data)} bytes) is not in the "
                f"compatibility manifest.{hint} Unknown images are never accepted, even if they report "
                "a supported version number; a new image has to be validated and added to the "
                "manifest by a component update first."
            )
        entry, image = hits[0]
        if req.model not in entry["models"]:
            raise AcquisitionError(
                f"{origin}: the image is coprocessor firmware {entry['version']} for "
                f"{', '.join(entry['models'])}, not for {req.model} (wrong hardware variant)"
            )
        typed = [(e, i) for e, i in hits if i["type"] == req.type]
        if not typed:
            raise AcquisitionError(
                f"{origin}: the image is {'/'.join(i['type'] for _, i in hits)} firmware, "
                f"not '{req.type}'"
            )
        entry, image = typed[0]
        if len(data) != image["size"]:
            raise AcquisitionError(
                f"{origin}: unexpected image size {len(data)} (expected {image['size']})"
            )
        if expected is not None and entry["id"] != expected[0]["id"]:
            raise VersionMismatchError(
                unavailable
                or f"{origin} provides coprocessor firmware {entry['version']}, not the requested {expected[0]['version']}"
            )
        return Resolved(
            entry_id=entry["id"],
            version=entry["version"],
            type=req.type,
            sha256=sha,
            size=len(data),
            data=data,
            origin=origin,
            hardware_validated=bool(entry["hardware_validation"]["validated"]),
        )

    # -- entry point ----------------------------------------------------
    def resolve(self, req: Request) -> Resolved:
        validate_request(req, self.manifest)
        expected = None
        if req.version != LATEST:
            expected = self.manifest.entry_for_version(req.model, req.type, req.version)
            if req.source != "local":
                # Reproducible/offline builds: an explicitly selected, already verified image.
                cached = self.cache.get_image(expected[1]["sha256"])
                if cached is not None:
                    return self.verify(
                        req,
                        cached,
                        f"cached image {expected[1]['sha256'][:12]}...",
                        expected,
                    )
        if req.source == "local":
            return self._local(req, expected)
        if req.source == "url":
            return self._url(req, expected)
        if req.source == "github":
            return self._github(req, expected)
        return self._shelly(req, expected)

    def _store(self, res: Resolved) -> Resolved:
        self.cache.put_image(res.data)
        return res

    def _local(self, req: Request, expected) -> Resolved:
        try:
            data = Path(req.path).read_bytes()
        except OSError as e:
            raise AcquisitionError(f"cannot read firmware file {req.path}: {e}") from e
        return self.verify(req, data, f"file {req.path}", expected)

    def _download_image(
        self, url: str, req: Request, expected, origin: str, digest: str | None = None
    ) -> Resolved:
        known = self.cache.get_json("downloads", url)
        if known is not None:
            data = self.cache.get_image(str(known[0]))
            if data is not None:
                return self.verify(req, data, origin, expected)
        data = self._get(url)
        if digest and digest.lower() != _sha(data):
            raise AcquisitionError(
                f"{origin}: download does not match the published digest (corrupted)"
            )
        res = self.verify(req, data, origin, expected)
        self.cache.put_json("downloads", url, res.sha256)
        return self._store(res)

    def _url(self, req: Request, expected) -> Resolved:
        return self._download_image(req.url, req, expected, f"URL {req.url}")

    # -- GitHub releases ------------------------------------------------
    def _github(self, req: Request, expected) -> Resolved:
        defaults = self.manifest.github_defaults(req.model, req.type)
        repo = (
            req.repository
            or (expected and expected[1].get("github", {}).get("repository"))
            or defaults.get("repository")
        )
        if not repo:
            raise AcquisitionError("'source: github' needs a 'repository'")
        release = req.release or LATEST
        if (
            expected is not None
            and req.release is None
            and "github" in expected[1]
            and repo == expected[1]["github"]["repository"]
        ):
            release = expected[1]["github"]["release"]
        template = req.asset or defaults.get("asset")
        if release != LATEST:
            asset = (template or "").replace("{release}", release)
            if expected is not None and req.asset is None and "github" in expected[1]:
                asset = expected[1]["github"]["asset"]
            if not asset:
                raise AcquisitionError("'source: github' needs an 'asset' name")
            url = GITHUB_DOWNLOAD.format(repository=repo, release=release, asset=asset)
            return self._download_image(
                url, req, expected, f"GitHub {repo} {release} {asset}"
            )
        releases = self._metadata(
            f"github-{repo}", GITHUB_RELEASES.format(repository=repo), req.refresh
        )
        if not isinstance(releases, list):
            raise AcquisitionError(f"unexpected GitHub release list for {repo}")
        skipped = []
        for rel in releases:
            if rel.get("draft") or (rel.get("prerelease") and req.channel != "beta"):
                continue
            tag = rel.get("tag_name", "")
            name = (template or "").replace("{release}", tag)
            asset = next(
                (a for a in rel.get("assets", []) if a.get("name") == name), None
            )
            if asset is None:
                continue
            digest = asset.get("digest") or ""
            digest = digest[7:] if digest.startswith("sha256:") else None
            origin = f"GitHub {repo} {tag} {name}"
            try:
                res = self._download_image(
                    asset["browser_download_url"], req, expected, origin, digest
                )
            except UnknownImageError:
                skipped.append(tag)
                continue
            except VersionMismatchError:
                continue  # looking for one specific version
            if skipped:
                self._warn(
                    f"newer GitHub release(s) {', '.join(skipped)} of {repo} contain coprocessor images "
                    f"that are not in the compatibility manifest and were skipped; using {tag}"
                )
            return res
        what = (
            f"coprocessor firmware {req.version}"
            if expected
            else "a supported coprocessor image"
        )
        raise AcquisitionError(f"no {req.channel} release of {repo} provides {what}")

    # -- Shelly servers -------------------------------------------------
    def _shelly_package(self, req: Request) -> tuple[str, str, str, str | None]:
        """(package URL, ESP version, build id, independent package SHA-256 or None)."""
        fw = self.manifest.model(req.model)["shelly_firmware"]
        app = fw["apps"][0]
        if fw["generation"] == "gen1":
            data = self._metadata("shelly-gen1", GEN1_METADATA, req.refresh)
            try:
                info = data["data"][app]
            except (KeyError, TypeError) as e:
                raise AcquisitionError(
                    f"Shelly's update service lists no firmware for {app}"
                ) from e
            url = info.get("beta_url" if req.channel == "beta" else "url")
            build = info.get("beta_ver" if req.channel == "beta" else "version")
            if not url or not build:
                raise AcquisitionError(
                    f"Shelly's update service offers no {req.channel} package for {app}"
                )
            version = build.split("/")[-1].lstrip("v").split("-g")[0]
            return url, version, build, None
        data = self._metadata(
            f"shelly-gen2-{app}", GEN2_METADATA.format(app=app), req.refresh
        )
        info = data.get(req.channel) if isinstance(data, dict) else None
        if not info or not info.get("url"):
            raise AcquisitionError(
                f"Shelly's update service offers no {req.channel} package for {app}"
            )
        url = info["url"]
        tail = url.rstrip("/").rsplit("/", 1)[-1].split(".")[0].lower()
        return (
            url,
            str(info.get("version", "?")),
            str(info.get("build_id", "?")),
            tail if re.fullmatch(r"[0-9a-f]{64}", tail) else None,
        )

    def _shelly(self, req: Request, expected) -> Resolved:
        fw = self.manifest.model(req.model)["shelly_firmware"]
        url, esp_version, build, package_sha = self._shelly_package(req)
        origin = f"Shelly {req.channel} package {fw['apps'][0]} {esp_version} (build {build})"
        unavailable = None
        if expected is not None:
            unavailable = (
                f"Coprocessor firmware {req.version} is not available from Shelly's {req.channel} channel: "
                f"its current package ({fw['apps'][0]} {esp_version}) carries a different coprocessor firmware. "
                "Shelly's update service offers only current packages, not a historical archive; "
                "use 'source: local' with a saved image for other versions."
            )
        key = f"{url}|{build}"
        known = self.cache.get_json("packages", key)
        if known is not None and isinstance(known[0], dict):
            data = self.cache.get_image(str(known[0].get("image")))
            if data is not None:
                return self.verify(req, data, origin, expected, unavailable)
        package = self._get(url)
        actual = _sha(package)
        if package_sha is not None and actual != package_sha:
            raise AcquisitionError(
                f"{origin}: package SHA-256 {actual} does not match the published {package_sha}"
            )
        try:
            image, info = extract_coprocessor(package, fw["layout"], fw["file"])
        except PackageError as e:
            raise AcquisitionError(f"{origin}: {e}") from e
        known_packages = {
            p.get("package_sha256")
            for e in self.manifest.m["coprocessor_firmware"]
            for p in e.get("provenance", [])
        }
        if package_sha is None and actual not in known_packages:
            _LOGGER.info(
                "%s: package %s is not in the provenance list; it is accepted only if its "
                "coprocessor image is a known one",
                origin,
                actual[:12],
            )
        res = self.verify(
            req, image, f"{origin} [{info.describe()}]", expected, unavailable
        )
        self.cache.put_json(
            "packages", key, {"image": res.sha256, "package_sha256": actual}
        )
        return self._store(res)
