"""Fetch a stored login from Plenum, for a driver on an acquisition node.

A driver's config carries a reference (`secret://plenum/lakeside`), never a
secret. At start the driver asks Plenum for it over HTTPS with the node's
token; Plenum answers only if one of this node's connections uses that
credential, and records the fetch. The login is held in memory only — never
written to disk, the config store or a log. When a device refuses it, the
driver calls `refresh` and gets the replacement the operator set in Plenum.

Standard library only, so it installs into any VOLTTRON venv without
pulling anything else in.
"""

from __future__ import annotations

import ipaddress
import json
import os
import ssl
import stat
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

REF_SCHEME = "secret://plenum/"
TOKEN_CREDENTIAL = "plenum-node-token"  # systemd LoadCredential= name
URL_VAR = "PLENUM_URL"
TOKEN_FILE_VAR = "PLENUM_NODE_TOKEN_FILE"
CA_FILE_VAR = "PLENUM_CA_FILE"


class CredentialError(RuntimeError):
    """Base for everything this client raises."""


class CredentialDenied(CredentialError):
    """Plenum refused: the token is unknown or revoked, or none of this
    node's connections uses the credential. Retrying will not help."""


class CredentialUnavailable(CredentialError):
    """Plenum could not be reached or could not answer (it may be down or
    restarting). A driver that starts while this is raised should retry."""


@dataclass(frozen=True)
class Credential:
    name: str
    kind: str
    username: str | None
    secret: str = field(repr=False)
    fetched_at: float = field(default=0.0, compare=False)

    def __repr__(self) -> str:
        return f"Credential(name={self.name!r}, kind={self.kind!r}, username={self.username!r})"


def parse_ref(ref: str) -> str:
    """'secret://plenum/lakeside' or 'lakeside' -> 'lakeside'."""
    ref = ref.strip()
    if ref.startswith(REF_SCHEME):
        ref = ref[len(REF_SCHEME) :]
    elif "://" in ref:
        raise ValueError(f"not a Plenum credential reference: {ref!r} (want {REF_SCHEME}<name>)")
    if not ref or "/" in ref:
        raise ValueError(f"not a credential name: {ref!r}")
    return ref


def _is_loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def token_path() -> tuple[Path | None, bool]:
    """Where the node's token is read from, and whether systemd provided it.
    Order: systemd's credential directory, PLENUM_NODE_TOKEN_FILE,
    $VOLTTRON_HOME/plenum-node-token."""
    creds = os.environ.get("CREDENTIALS_DIRECTORY")
    if creds and (Path(creds) / TOKEN_CREDENTIAL).is_file():
        return Path(creds) / TOKEN_CREDENTIAL, True
    if os.environ.get(TOKEN_FILE_VAR):
        return Path(os.environ[TOKEN_FILE_VAR]), False
    if os.environ.get("VOLTTRON_HOME"):
        return Path(os.environ["VOLTTRON_HOME"]) / TOKEN_CREDENTIAL, False
    return None, False


def read_token(path: Path, *, check_mode: bool = True) -> str:
    if not path.is_file():
        raise CredentialError(f"no node token at {path}")
    if check_mode:
        mode = stat.S_IMODE(path.stat().st_mode)
        if mode & 0o077:
            raise CredentialError(f"{path} is readable by others (mode {mode:o}); chmod 600 it")
    token = path.read_text(encoding="ascii").strip()
    if not token:
        raise CredentialError(f"{path} is empty")
    return token


class CredentialClient:
    """One per process. Thread-safe; caches each credential in memory.

    url       Plenum's base URL, e.g. https://plenum.example.org. Plain http is
              refused except to this host (loopback).
    token     the node token; or token_file; or found by `token_path()`.
    ca_file   Plenum's CA certificate (PEM). When given it is the only trust
              anchor — pinning Plenum's CA rather than turning verification
              off. Without it the system's trust store is used.
    min_refresh_s  a `refresh` sooner than this after the last fetch returns
              the cached value, so a device that keeps refusing a login does
              not turn into a stream of requests.
    """

    def __init__(
        self,
        url: str,
        token: str | None = None,
        *,
        token_file: str | Path | None = None,
        ca_file: str | Path | None = None,
        timeout: float = 10.0,
        attempts: int = 3,
        min_refresh_s: float = 30.0,
    ):
        parts = urllib.parse.urlsplit(url.rstrip("/"))
        if parts.scheme not in ("https", "http") or not parts.hostname:
            raise ValueError(f"not a Plenum URL: {url!r}")
        if parts.scheme == "http" and not _is_loopback(parts.hostname):
            raise ValueError(
                "plain http to another host would send the token in the clear; use https"
            )
        self.base = url.rstrip("/")
        if token is None:
            if token_file is not None:
                token = read_token(Path(token_file))
            else:
                path, systemd = token_path()
                if path is None:
                    raise CredentialError(
                        f"no node token: set {TOKEN_FILE_VAR}, VOLTTRON_HOME, or pass token_file"
                    )
                token = read_token(path, check_mode=not systemd)
        self._token = token
        self._ctx = ssl.create_default_context(cafile=str(ca_file) if ca_file else None)
        self.timeout = timeout
        self.attempts = max(1, attempts)
        self.min_refresh_s = min_refresh_s
        self._cache: dict[str, Credential] = {}
        self._lock = threading.Lock()

    @classmethod
    def from_environment(cls, url: str | None = None, **kw) -> CredentialClient:
        """PLENUM_URL, PLENUM_CA_FILE and the token from `token_path()`."""
        url = url or os.environ.get(URL_VAR)
        if not url:
            raise CredentialError(f"set {URL_VAR} to Plenum's address")
        kw.setdefault("ca_file", os.environ.get(CA_FILE_VAR) or None)
        return cls(url, **kw)

    def __repr__(self) -> str:
        return f"CredentialClient({self.base!r})"

    def get(self, ref: str) -> Credential:
        """The credential, from memory if already fetched."""
        name = parse_ref(ref)
        with self._lock:
            hit = self._cache.get(name)
        return hit if hit is not None else self._fetch(name)

    def refresh(self, ref: str) -> Credential:
        """Fetch again — call this when the device refused the login."""
        name = parse_ref(ref)
        with self._lock:
            hit = self._cache.get(name)
        if hit is not None and time.monotonic() - hit.fetched_at < self.min_refresh_s:
            return hit
        return self._fetch(name)

    def forget(self, ref: str | None = None) -> None:
        with self._lock:
            if ref is None:
                self._cache.clear()
            else:
                self._cache.pop(parse_ref(ref), None)

    def _fetch(self, name: str) -> Credential:
        url = f"{self.base}/api/node/credentials/{urllib.parse.quote(name, safe='')}"
        req = urllib.request.Request(
            url, headers={"Authorization": f"Bearer {self._token}", "Accept": "application/json"}
        )
        last: Exception | None = None
        for attempt in range(self.attempts):
            try:
                with urllib.request.urlopen(req, timeout=self.timeout, context=self._ctx) as resp:
                    body = json.loads(resp.read().decode("utf-8"))
                break
            except urllib.error.HTTPError as exc:
                if exc.code in (401, 403):
                    raise CredentialDenied(
                        f"Plenum refused {name!r} for this node (token revoked, or no connection "
                        "on this node uses it)"
                    ) from None
                last = exc
                if exc.code < 500:
                    raise CredentialUnavailable(
                        f"Plenum answered {exc.code} for {name!r}"
                    ) from None
            except (urllib.error.URLError, OSError, ValueError) as exc:
                last = exc
            if attempt + 1 < self.attempts:
                time.sleep(0.5 * (2**attempt))
        else:
            raise CredentialUnavailable(f"could not fetch {name!r} from Plenum: {last}") from None
        cred = Credential(
            name=body["name"],
            kind=body.get("kind", "login"),
            username=body.get("username"),
            secret=body["secret"],
            fetched_at=time.monotonic(),
        )
        with self._lock:
            self._cache[name] = cred
        return cred
