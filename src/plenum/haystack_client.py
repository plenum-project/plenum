"""A reader of a Haystack server (0.34.0; docs/data-integration.md, Haystack
sources).

Haystack is an open protocol many building systems speak: a server answers
`about` (what it is), `read` (its records that match a filter) and `hisRead`
(the stored history of one point). This file is a client for those three and
for signing in. It only ever reads: there is no call here that writes to a
server, and none is to be added.

Signing in is the part servers differ in. Three ways are known here:

- `haystack`: the protocol's own sign-in. The client says hello with a user
  name, the server answers with a SCRAM challenge, and the password is proven
  without being sent. The server then gives a token for the calls that follow.
- `station`: a server that runs inside a building controller's own web
  service signs in through that service's sign-in page, which is also SCRAM,
  and gives a session cookie.
- `basic`: the user name and password with every call. Only over TLS.

`auto` asks the server which it is: a server that speaks the protocol's own
sign-in answers a hello with a challenge; one behind a sign-in page sends the
caller to that page.

Only the standard library is used, so nothing is added to an install.
"""

from __future__ import annotations

import base64
import datetime as dt
import hashlib
import hmac
import http.cookiejar
import json
import re
import secrets
import ssl
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from typing import Any

SIGN_INS = ("auto", "haystack", "station", "basic")
TIMEOUT = 60.0  # seconds one call may take
MAX_BODY = 200_000_000  # bytes: a larger answer is not read
_LOGIN_TYPE = "application/x-niagara-login-support"
_HASHES = {"SHA-256": "sha256", "SHA-512": "sha512", "SHA-1": "sha1"}


class HaystackError(Exception):
    """The server could not be read: said in words a person can act on."""


class SignInRefused(HaystackError):
    """The server did not accept the user name and password."""


class ServerSaid(HaystackError):
    """The server answered, and its answer is that it could not do what was
    asked (a point with no history, a range it does not take)."""


# --- values ---------------------------------------------------------------------------
#
# A server answers in JSON in one of two forms. The older writes every value
# as text with a letter in front ("n:72.5 °F", "r:abc Name", "m:"); the newer
# writes plain JSON values and an object with `_kind` for the rest. Both are
# read into the same Python values: a number as `Num`, a reference as `Ref`,
# a time as an aware datetime, a marker as True, text as str.


@dataclass(frozen=True)
class Num:
    value: float
    unit: str | None = None


@dataclass(frozen=True)
class Ref:
    id: str
    dis: str | None = None


_NA = object()  # "not available": a value the server has none for


def _time(text: str) -> dt.datetime | None:
    """`2026-12-14T00:00:00.015-08:00 Los_Angeles` -> an aware datetime."""
    try:
        ts = dt.datetime.fromisoformat(text.strip().split(" ")[0].replace("Z", "+00:00"))
    except ValueError:
        return None
    return ts if ts.tzinfo is not None else None


def _number(text: str) -> Any:
    head, _, unit = text.strip().partition(" ")
    try:
        return Num(float(head), unit.strip() or None)  # also INF, -INF, NaN
    except ValueError:
        return None


def decode(value: Any) -> Any:
    """One JSON value of an answer as a Python value (see above). What is not
    understood comes back as None, never as an error: one odd tag must not
    lose a point list."""
    if value is None or isinstance(value, (bool, int, float)):
        if isinstance(value, bool) or value is None:
            return value
        return Num(float(value))
    if isinstance(value, str):
        if len(value) < 2 or value[1] != ":":
            return value
        code, rest = value[0], value[2:]
        if code == "s":
            return rest
        if code == "n":
            return _number(rest)
        if code == "r":
            ident, _, dis = rest.partition(" ")
            return Ref(ident.lstrip("@"), dis.strip() or None)
        if code == "m":
            return True
        if code == "t":
            return _time(rest)
        if code == "z":
            return _NA
        if code in "-x":  # removed; an encoded value of another kind
            return None
        if code in "dhucb":  # a date, a time of day, a uri, a coordinate, binary: kept as text
            return rest
        return value
    if isinstance(value, dict):
        kind = value.get("_kind")
        if kind == "number":
            raw = value.get("val")
            if isinstance(raw, str):
                return _number(f"{raw} {value.get('unit') or ''}")
            if isinstance(raw, (int, float)) and not isinstance(raw, bool):
                unit = value.get("unit")
                return Num(float(raw), unit if isinstance(unit, str) and unit else None)
            return None
        if kind == "ref":
            ident = value.get("val")
            if not isinstance(ident, str):
                return None
            dis = value.get("dis")
            return Ref(ident.lstrip("@"), dis if isinstance(dis, str) and dis else None)
        if kind == "marker":
            return True
        if kind == "dateTime":
            return _time(str(value.get("val") or ""))
        if kind == "na":
            return _NA
        if kind in ("date", "time", "uri", "symbol", "coord", "xstr"):
            raw = value.get("val")
            return raw if isinstance(raw, str) else None
        if kind in ("remove", "grid"):
            return None
        if kind is None or kind == "dict":
            return {k: decode(v) for k, v in value.items() if k != "_kind"}
        return None
    if isinstance(value, list):
        return [decode(v) for v in value]
    return None


def is_na(value: Any) -> bool:
    return value is _NA


@dataclass
class Grid:
    """An answer: some facts about it (`meta`) and its rows."""

    meta: dict[str, Any] = field(default_factory=dict)
    rows: list[dict[str, Any]] = field(default_factory=list)


def read_grid(text: str) -> Grid:
    """An answer's text as a `Grid`. Raises `HaystackError` for what is not a
    grid, and for a grid that says the server could not do what was asked."""
    try:
        doc = json.loads(text)
    except ValueError:
        raise HaystackError(
            "the server did not answer in JSON: " + " ".join(text[:200].split())
        ) from None
    if not isinstance(doc, dict) or not isinstance(doc.get("rows", []), list):
        raise HaystackError("the server's answer is not a Haystack grid")
    meta = decode({k: v for k, v in (doc.get("meta") or {}).items()}) or {}
    if meta.get("err"):
        raise ServerSaid(f"the server said: {meta.get('dis') or 'an error, with no reason'}")
    rows = []
    for row in doc.get("rows") or []:
        if isinstance(row, dict):
            rows.append({k: decode(v) for k, v in row.items()})
    return Grid(meta, rows)


# --- SCRAM ------------------------------------------------------------------------------


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def _unb64url(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _saslname(user: str) -> str:
    return user.replace("=", "=3D").replace(",", "=2C")


class Scram:
    """The client's side of one SCRAM exchange: the password is proven to the
    server, and the server proves it knows it too, without it being sent."""

    def __init__(self, user: str, password: str, hash_name: str = "sha256") -> None:
        self.hash_name = hash_name
        self.password = password
        self.nonce = secrets.token_hex(16)
        self.first_bare = f"n={_saslname(user)},r={self.nonce}"
        self._auth = b""
        self._salted = b""

    def first(self) -> str:
        return "n,," + self.first_bare

    def final(self, server_first: str) -> str:
        """The answer to the server's challenge. Raises `HaystackError` for a
        challenge that is not one."""
        server_first = server_first.strip()
        try:
            parts = dict(p.split("=", 1) for p in server_first.split(","))
            nonce, salt, rounds = parts["r"], base64.b64decode(parts["s"]), int(parts["i"])
        except (KeyError, ValueError):
            raise HaystackError("the server's sign-in challenge could not be read") from None
        if not nonce.startswith(self.nonce) or not 1 <= rounds <= 10_000_000:
            raise HaystackError("the server's sign-in challenge is not for this sign-in")
        self._salted = hashlib.pbkdf2_hmac(self.hash_name, self.password.encode(), salt, rounds)
        without_proof = f"c={base64.b64encode(b'n,,').decode()},r={nonce}"
        self._auth = f"{self.first_bare},{server_first},{without_proof}".encode()
        client_key = hmac.new(self._salted, b"Client Key", self.hash_name).digest()
        stored = hashlib.new(self.hash_name, client_key).digest()
        signature = hmac.new(stored, self._auth, self.hash_name).digest()
        proof = bytes(a ^ b for a, b in zip(client_key, signature, strict=True))
        return f"{without_proof},p={base64.b64encode(proof).decode()}"

    def verify(self, server_final: str) -> bool:
        """Did the server prove it knows the password too?"""
        server_key = hmac.new(self._salted, b"Server Key", self.hash_name).digest()
        expect = base64.b64encode(hmac.new(server_key, self._auth, self.hash_name).digest())
        parts = dict(p.split("=", 1) for p in server_final.strip().split(",") if "=" in p)
        return hmac.compare_digest(parts.get("v", "").encode(), expect)


# --- the client -------------------------------------------------------------------------


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_a: Any, **_k: Any) -> None:
        return None


def _params(header: str) -> tuple[str, dict[str, str]]:
    """`SCRAM handshakeToken=abc, hash=SHA-256` -> ("scram", {...})."""
    scheme, _, rest = header.strip().partition(" ")
    out = {}
    for part in rest.split(","):
        name, eq, value = part.strip().partition("=")
        if eq:
            out[name.strip()] = value.strip().strip('"')
    return scheme.lower(), out


class Client:
    """One server, signed in to when first needed and again when the server
    forgets the session. Not for use from two threads at once."""

    def __init__(
        self,
        uri: str,
        username: str | None = None,
        password: str | None = None,
        sign_in: str = "auto",
        ca_file: str | None = None,
        verify_tls: bool = True,
        timeout: float = TIMEOUT,
    ) -> None:
        self.base = uri.strip().rstrip("/")
        parsed = urllib.parse.urlsplit(self.base)
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            raise HaystackError("the address starts with https:// or http://")
        self.origin = f"{parsed.scheme}://{parsed.netloc}"
        self.username, self.password = username, password or ""
        self.sign_in = sign_in if sign_in in SIGN_INS else "auto"
        self.timeout = timeout
        self.signed_in_as: str | None = None  # the way that worked
        self.requests = 0
        self._token: str | None = None
        self._jar = http.cookiejar.CookieJar()
        handlers: list[Any] = [urllib.request.HTTPCookieProcessor(self._jar), _NoRedirect()]
        if parsed.scheme == "https":
            ctx = ssl.create_default_context(cafile=ca_file or None)
            if not verify_tls:
                ctx.check_hostname = False
                ctx.verify_mode = ssl.CERT_NONE
            handlers.append(urllib.request.HTTPSHandler(context=ctx))
        self._opener = urllib.request.build_opener(*handlers)

    # one call, whatever it answers
    def _call(
        self,
        url: str,
        headers: dict[str, str] | None = None,
        body: bytes | None = None,
        method: str | None = None,
    ) -> tuple[int, str, Any]:
        req = urllib.request.Request(url, data=body, headers=headers or {}, method=method)  # noqa: S310 - http(s) only, checked in __init__
        self.requests += 1
        try:
            with self._opener.open(req, timeout=self.timeout) as r:
                return r.status, r.read(MAX_BODY).decode("utf-8", "replace"), r.headers
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read(MAX_BODY).decode("utf-8", "replace"), exc.headers
        except ssl.SSLCertVerificationError as exc:
            raise HaystackError(
                f"the server's certificate is not trusted ({exc.verify_message}). Give the "
                "file of the authority that signed it"
            ) from None
        except (urllib.error.URLError, OSError, TimeoutError) as exc:
            reason = getattr(exc, "reason", exc)
            raise HaystackError(f"{self.origin} cannot be reached: {reason}") from None

    # --- signing in

    def login(self) -> str:
        """Sign in. -> the way that worked. Raises `SignInRefused` for a wrong
        user name or password, `HaystackError` for a server that cannot be
        reached or signs in a way not known here."""
        self._token, self.signed_in_as = None, None
        self._jar.clear()
        if not self.username:
            self.signed_in_as = "none"
            return "none"
        way = self.sign_in
        if way == "basic":
            self.signed_in_as = "basic"
            return way
        if way in ("auto", "haystack"):
            got = self._hello()
            if got:
                self.signed_in_as = "haystack"
                return "haystack"
            if way == "haystack":
                raise HaystackError("the server does not sign in the Haystack way")
        self._station()
        self.signed_in_as = "station"
        return "station"

    def _hello(self) -> bool:
        """The protocol's own sign-in. -> False for a server that does not
        answer a hello with a challenge (it signs in another way)."""
        url = self.base + "/about"
        status, _, headers = self._call(
            url, {"Authorization": f"HELLO username={_b64url((self.username or '').encode())}"}
        )
        scheme, p = _params(headers.get("WWW-Authenticate") or "")
        if status != 401 or scheme != "scram":
            if status == 401 and scheme == "basic":
                raise HaystackError(
                    "the server asks for the user name and password with every call: "
                    "choose the basic sign-in for it"
                )
            if status == 401 and scheme and scheme != "hello":
                raise HaystackError(f"the server signs in with {scheme.upper()}, not known here")
            if status in (401, 403):  # it took the hello, and not the user
                raise SignInRefused("the server does not know this user")
            return False  # sent elsewhere to sign in, or not asked to at all
        hash_name = _HASHES.get((p.get("hash") or "SHA-256").upper())
        if hash_name is None:
            raise HaystackError(f"the server signs in with {p.get('hash')}, not known here")
        scram = Scram(self.username or "", self.password, hash_name)
        token = p.get("handshakeToken", "")

        def step(data: str) -> tuple[int, dict[str, str], Any]:
            auth = f"SCRAM handshakeToken={token}, data={_b64url(data.encode())}"
            status, _, headers = self._call(url, {"Authorization": auth})
            _, got = _params(headers.get("WWW-Authenticate") or "")
            return status, got, headers

        status, p, headers = step(scram.first())
        if status != 401 or "data" not in p:
            raise SignInRefused("the server does not know this user")
        token = p.get("handshakeToken", token)
        final = scram.final(_unb64url(p["data"]).decode())
        status, _, headers = step(final)
        if status != 200:
            raise SignInRefused("the server refused the user name or password")
        _, info = _params("x " + (headers.get("Authentication-Info") or ""))
        if "data" in info and not scram.verify(_unb64url(info["data"]).decode()):
            raise HaystackError("the server did not prove it knows the password: not signed in")
        if not info.get("authToken"):
            raise HaystackError("the server signed in but gave no token")
        self._token = info["authToken"]
        return True

    def _station(self) -> None:
        """A controller's own web sign-in: its sign-in page's SCRAM exchange,
        which leaves a session cookie."""
        user = self.username or ""
        form = {"Content-Type": _LOGIN_TYPE}
        self._call(self.origin + "/prelogin?clear=true")
        status, _, _ = self._call(
            self.origin + "/prelogin?" + urllib.parse.urlencode({"j_username": user}),
            body=b"",
            method="POST",
        )
        if status >= 400:
            raise HaystackError(
                f"the server has no sign-in known here (its sign-in page answered {status})"
            )
        host = urllib.parse.urlsplit(self.origin).hostname or ""
        self._jar.set_cookie(
            http.cookiejar.Cookie(
                0,
                "niagara_userid",
                urllib.parse.quote(user),
                None,
                False,
                host,
                False,
                False,
                "/",
                True,
                self.origin.startswith("https"),
                None,
                False,
                None,
                None,
                {},
            )  # fmt: skip
        )
        scram = Scram(user, self.password)
        check = self.origin + "/j_security_check"
        status, server_first, _ = self._call(
            check,
            form,
            f"action=sendClientFirstMessage&clientFirstMessage={scram.first()}".encode(),
            "POST",
        )
        if status != 200 or "r=" not in server_first:
            raise SignInRefused("the server does not know this user, or it may not sign in here")
        final = scram.final(server_first)
        status, server_final, _ = self._call(
            check,
            form,
            f"action=sendClientFinalMessage&clientFinalMessage={final}".encode(),
            "POST",
        )
        if status != 200 or not scram.verify(server_final):
            raise SignInRefused("the server refused the user name or password")
        status, _, _ = self._call(check, form, b"", "POST")
        if status >= 400:
            raise SignInRefused(f"the server did not finish the sign-in (it answered {status})")

    # --- reading

    def _headers(self) -> dict[str, str]:
        out = {"Accept": "application/json"}
        if self._token:
            out["Authorization"] = f"BEARER authToken={self._token}"
        elif self.signed_in_as == "basic":
            pair = f"{self.username}:{self.password}".encode()
            out["Authorization"] = "Basic " + base64.b64encode(pair).decode()
        return out

    def op(self, name: str, **params: str) -> Grid:
        """Call one read operation. Signs in first when not signed in, and
        once more when the server has forgotten the session."""
        if self.signed_in_as is None:
            self.login()
        url = f"{self.base}/{name}"
        if params:
            url += "?" + urllib.parse.urlencode(params)
        for again in (False, True):
            status, text, headers = self._call(url, self._headers())
            if status == 200:
                return read_grid(text)
            if status in (301, 302, 303, 307, 401, 403) and not again and self.username:
                self.login()
                continue
            if status in (401, 403):
                raise SignInRefused(f"the server refused this user for {name} ({status})")
            if status in (301, 302, 303, 307):
                where = headers.get("Location") or "another page"
                raise HaystackError(f"the server sent {name} to {where}: is the address right?")
            if status == 404:
                raise HaystackError(f"the server has nothing at {url.split('?')[0]}")
            raise HaystackError(f"the server answered {status} to {name}")
        raise HaystackError(f"the server did not answer {name}")  # pragma: no cover

    def about(self) -> dict[str, Any]:
        rows = self.op("about").rows
        return rows[0] if rows else {}

    def read(self, filter: str, limit: int | None = None) -> list[dict[str, Any]]:
        """The records that match a filter, at most `limit` of them."""
        params = {"filter": filter}
        if limit:
            params["limit"] = str(limit)
        return self.op("read", **params).rows

    def his_read(self, point: str, range: str) -> list[tuple[dt.datetime, Any]]:
        """One point's stored history in a range, oldest first, as (time,
        value): a number, true or false, or text. Rows with no time or no
        value are left out."""
        out = []
        for row in self.op("hisRead", id="@" + point, range=range).rows:
            ts, value = row.get("ts"), row.get("val")
            if not isinstance(ts, dt.datetime) or value is None or is_na(value):
                continue
            if isinstance(value, Num):
                value = value.value
            if isinstance(value, (bool, int, float, str)):
                out.append((ts, value))
        return out

    def close(self) -> None:
        """Let go of the session. The server forgets one by itself too."""
        self._token, self.signed_in_as = None, None
        self._jar.clear()


def since_range(start: dt.datetime, end: dt.datetime) -> str:
    """A `hisRead` range from one time to another, both aware."""

    def text(ts: dt.datetime) -> str:
        return ts.astimezone(dt.UTC).strftime("%Y-%m-%dT%H:%M:%S") + "Z UTC"

    return f"{text(start)},{text(end)}"


def day_range(start: dt.datetime, end: dt.datetime) -> str:
    """The same as whole days, for a server that does not take times: a day
    earlier and a day later than asked, since the server reads a day in the
    point's own time zone. The reader drops what is outside."""
    first = (start.astimezone(dt.UTC) - dt.timedelta(days=1)).date()
    last = (end.astimezone(dt.UTC) + dt.timedelta(days=1)).date()
    return f"{first.isoformat()},{last.isoformat()}"


_SEGMENT = re.compile(r"\$([0-9A-Fa-f]{2})")


def unescape(segment: str) -> str:
    """A controller writes a name's other characters as `$20`: as text."""
    return _SEGMENT.sub(lambda m: chr(int(m.group(1), 16)), segment)
