"""HTTPS fetching with certificate verification that is never disabled.

Shelly's update hosts present certificates of Shelly's own root CA
("O = Allterco"); for them only that root (shelly_root_ca.pem, a public
certificate) is trusted.  Every other host is verified against the system /
certifi trust store.  Plain http:// is refused, except that package URLs of
Shelly's own hosts are rewritten to https:// on the same host.
"""

from __future__ import annotations

from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

SHELLY_ROOT_CA = Path(__file__).with_name("shelly_root_ca.pem")
SHELLY_CA_HOSTS = frozenset(
    {"firmware.shelly.cloud", "updates.shelly.cloud", "fwcdn.shelly.cloud"}
)
SHELLY_HOSTS = SHELLY_CA_HOSTS | {"api.shelly.cloud", "repo.shelly.cloud"}
USER_AGENT = "ESPHome-shelly_dimmer-firmware-acquisition"
TIMEOUT = 60
MAX_DOWNLOAD = 16 * 1024 * 1024


class FetchError(Exception):
    """The download failed or was refused."""


def secure_url(url: str) -> str:
    """The https:// URL to fetch, or FetchError for an unauthenticated URL."""
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    if parts.scheme == "http" and host in SHELLY_HOSTS:
        return urlunsplit(("https",) + tuple(parts[1:]))
    if parts.scheme != "https":
        raise FetchError(
            f"refusing {url}: only https:// downloads (verified TLS) are allowed"
        )
    return url


def trust_for(url: str) -> str | bool:
    """`verify` argument for requests: the Shelly root CA for Shelly's update hosts."""
    host = (urlsplit(url).hostname or "").lower()
    return str(SHELLY_ROOT_CA) if host in SHELLY_CA_HOSTS else True


class Transport:
    """Fetches bytes; tests replace it with an in-memory fake."""

    def get(self, url: str) -> bytes:  # pragma: no cover - interface
        raise NotImplementedError


def _session():
    """requests session; Shelly's update hosts get a context that trusts only the Shelly root CA.

    Their certificates carry the host name only in the subject CN (no subjectAltName), so
    hostname_checks_common_name is enabled for exactly these hosts.  Chain and host name
    are still verified; nothing is ever accepted unverified."""
    import ssl

    import requests
    from requests.adapters import HTTPAdapter

    class _ShellyAdapter(HTTPAdapter):
        def init_poolmanager(self, *args, **kwargs):
            ctx = ssl.create_default_context(cafile=str(SHELLY_ROOT_CA))
            ctx.check_hostname = True
            ctx.verify_mode = ssl.CERT_REQUIRED
            ctx.hostname_checks_common_name = True
            kwargs["ssl_context"] = ctx
            return super().init_poolmanager(*args, **kwargs)

    session = requests.Session()
    for host in SHELLY_CA_HOSTS:
        session.mount(f"https://{host}/", _ShellyAdapter())
    return session


class RequestsTransport(Transport):
    def __init__(self) -> None:
        self._s = None

    def get(self, url: str) -> bytes:
        import requests  # ESPHome dependency; imported lazily

        url = secure_url(url)
        if self._s is None:
            self._s = _session()
        try:
            with self._s.get(
                url,
                timeout=TIMEOUT,
                verify=trust_for(url),
                headers={"User-Agent": USER_AGENT},
                stream=True,
                allow_redirects=True,
            ) as r:
                # Redirects must stay on https (requests verifies every hop).
                if not r.url.startswith("https://"):
                    raise FetchError(f"{url} redirected to an insecure URL")
                r.raise_for_status()
                data = bytearray()
                for chunk in r.iter_content(65536):
                    data += chunk
                    if len(data) > MAX_DOWNLOAD:
                        raise FetchError(
                            f"{url}: download exceeds {MAX_DOWNLOAD} bytes"
                        )
                return bytes(data)
        except requests.exceptions.SSLError as e:
            raise FetchError(f"TLS verification failed for {url}: {e}") from e
        except requests.exceptions.RequestException as e:
            raise FetchError(f"download of {url} failed: {e}") from e
