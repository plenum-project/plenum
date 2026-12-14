"""0.34.0: Haystack sources. Plenum signs in to a server that keeps history,
lists its points when a person asks, and reads the stored history of the
ones a person bound, a day of one point a request. The building is
test_points' world; the server is a stand-in started for the test, which
signs in the three ways a real one does and counts what it is asked."""

import base64
import datetime as dt
import hashlib
import hmac
import json
import os
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from plenum import haystack_client as hc
from plenum import haystack_reader, keystore, ops
from plenum.ops import credentials as creds
from plenum.ops import haystack, sync
from tests.test_point_data import _clear
from tests.test_points import BRICK_POINTS, ZAT, ZSP, world  # noqa: F401  (fixture)

assert BRICK_POINTS

USER, PASSWORD = "plenum", "s3cret-pw!"
FLOW = "C.Drivers.Net.Floor1.VAV_101.points.AirFlow"
ALARM = "C.Drivers.Net.Floor1.VAV_101.points.Alarm"
KW = "p:demo:r:2b5c8acc-44a2991d"


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def _unb64url(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


class Station:
    """A Haystack server, as much of one as Plenum uses."""

    def __init__(self, mode: str = "station", form: str = "text") -> None:
        self.mode = mode  # station | haystack | basic | open
        self.form = form  # text: "n:72 cfm"; kinds: {"_kind": "number", ...}
        self.salt, self.rounds = os.urandom(16), 4096
        self.records: list[dict] = []
        self.history: dict[str, list[tuple[dt.datetime, object]]] = {}
        self.asked: list[tuple[str, dict]] = []  # every operation asked for
        self.sessions: set[str] = set()
        self.times_refused = False  # a server that takes whole days only
        self.fail = 0  # answer this many operations with a 500
        self.active = self.most_at_once = 0
        self._scram: dict[str, dict] = {}
        self._lock = threading.Lock()
        station = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_a):
                pass

            def do_GET(self):
                station.handle(self)

            do_POST = do_GET  # noqa: N815

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        self.base = f"http://127.0.0.1:{self.port}"
        self.uri = self.base + ("/haystack" if mode == "station" else "/api/demo")
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    # --- values, in the form this server writes them
    def num(self, value: float, unit: str | None = None):
        if self.form == "text":
            return f"n:{value}" + (f" {unit}" if unit else "")
        return {"_kind": "number", "val": value, **({"unit": unit} if unit else {})}

    def ref(self, ident: str, dis: str | None = None):
        if self.form == "text":
            return f"r:{ident}" + (f" {dis}" if dis else "")
        return {"_kind": "ref", "val": ident, **({"dis": dis} if dis else {})}

    def marker(self):
        return "m:" if self.form == "text" else {"_kind": "marker"}

    def time(self, ts: dt.datetime):
        local = ts.astimezone(dt.timezone(dt.timedelta(hours=-8)))
        if self.form == "text":
            return f"t:{local.isoformat(timespec='milliseconds')} Los_Angeles"
        return {"_kind": "dateTime", "val": local.isoformat(), "tz": "Los_Angeles"}

    # --- answering
    def _send(self, h, status, body=b"", headers=()):
        h.send_response(status)
        for name, value in headers:
            h.send_header(name, value)
        h.send_header("Content-Length", str(len(body)))
        h.end_headers()
        h.wfile.write(body)

    def _grid(self, h, rows, meta=None):
        doc = {"meta": {"ver": "3.0", **(meta or {})}, "cols": [], "rows": rows}
        self._send(h, 200, json.dumps(doc).encode(), [("Content-Type", "application/json")])

    def _challenge(self, client_first_bare: str) -> tuple[str, dict]:
        nonce = client_first_bare.split("r=", 1)[1] + "srv"
        first = f"r={nonce},s={base64.b64encode(self.salt).decode()},i={self.rounds}"
        return first, {"bare": client_first_bare, "first": first}

    def _proven(self, state: dict, client_final: str) -> str | None:
        without, proof = client_final.rsplit(",p=", 1)
        salted = hashlib.pbkdf2_hmac("sha256", PASSWORD.encode(), self.salt, self.rounds)
        auth = f"{state['bare']},{state['first']},{without}".encode()
        key = hmac.new(salted, b"Client Key", "sha256").digest()
        sig = hmac.new(hashlib.sha256(key).digest(), auth, "sha256").digest()
        if base64.b64encode(bytes(a ^ b for a, b in zip(key, sig, strict=True))).decode() != proof:
            return None
        server = hmac.new(hmac.new(salted, b"Server Key", "sha256").digest(), auth, "sha256")
        return "v=" + base64.b64encode(server.digest()).decode()

    def handle(self, h) -> None:
        url = urllib.parse.urlsplit(h.path)
        query = dict(urllib.parse.parse_qsl(url.query))
        body = h.rfile.read(int(h.headers.get("Content-Length") or 0)).decode()
        cookie = h.headers.get("Cookie") or ""
        auth = h.headers.get("Authorization") or ""
        # a controller's own sign-in page
        if self.mode == "station" and url.path == "/prelogin":
            return self._send(h, 302 if "clear" in query else 200)
        if self.mode == "station" and url.path == "/j_security_check":
            if "sendClientFirstMessage" in body:
                bare = body.split("clientFirstMessage=n,,", 1)[1]
                if f"n={USER}," not in bare:
                    return self._send(h, 200, b"unknown user")
                first, state = self._challenge(bare)
                session = os.urandom(8).hex()
                self._scram[session] = state
                return self._send(
                    h, 200, first.encode(), [("Set-Cookie", f"JSESSIONID={session}; Path=/")]
                )
            session = (
                cookie.split("JSESSIONID=")[-1].split(";")[0] if "JSESSIONID=" in cookie else ""
            )
            state = self._scram.get(session)
            if "sendClientFinalMessage" in body and state:
                final = self._proven(state, body.split("clientFinalMessage=", 1)[1])
                if final is None:
                    return self._send(h, 200, b"e=invalid-proof")
                state["ok"] = True
                return self._send(h, 200, final.encode())
            if state and state.get("ok"):
                self.sessions.add(session)
                return self._send(h, 302, headers=[("Location", self.base + "/ord")])
            return self._send(h, 403)
        op = url.path.removeprefix(urllib.parse.urlsplit(self.uri).path).strip("/")
        if not url.path.startswith(urllib.parse.urlsplit(self.uri).path):
            return self._send(h, 404)
        # who is asking
        if self.mode == "station":
            session = (
                cookie.split("JSESSIONID=")[-1].split(";")[0] if "JSESSIONID=" in cookie else ""
            )
            if session not in self.sessions:
                return self._send(h, 302, headers=[("Location", self.base + "/login")])
        elif self.mode == "haystack":
            scheme, _, rest = auth.partition(" ")
            said = dict(p.strip().split("=", 1) for p in rest.split(",") if "=" in p)
            if scheme == "BEARER" and said.get("authToken") in self.sessions:
                pass
            elif scheme == "HELLO":
                if _unb64url(said.get("username", "")).decode() != USER:
                    return self._send(h, 403)
                token = os.urandom(8).hex()
                self._scram[token] = {}
                return self._send(
                    h,
                    401,
                    headers=[("WWW-Authenticate", f"SCRAM handshakeToken={token}, hash=SHA-256")],
                )
            elif scheme == "SCRAM" and said.get("handshakeToken") in self._scram:
                token = said["handshakeToken"]
                data = _unb64url(said["data"]).decode()
                state = self._scram[token]
                if not state:
                    first, state = self._challenge(data.removeprefix("n,,"))
                    self._scram[token] = state
                    data = _b64url(first.encode())
                    again = f"SCRAM handshakeToken={token}, hash=SHA-256, data={data}"
                    return self._send(h, 401, headers=[("WWW-Authenticate", again)])
                final = self._proven(state, data)
                if final is None:
                    return self._send(h, 403)
                bearer = os.urandom(8).hex()
                self.sessions.add(bearer)
                info = f"authToken={bearer}, data={_b64url(final.encode())}"
                h.headers["Authorization"] = f"BEARER authToken={bearer}"
                return self._answer(h, op, query, [("Authentication-Info", info)])
            else:
                return self._send(h, 401, headers=[("WWW-Authenticate", "HELLO")])
        elif self.mode == "basic":
            pair = base64.b64encode(f"{USER}:{PASSWORD}".encode()).decode()
            if auth != f"Basic {pair}":
                return self._send(h, 401, headers=[("WWW-Authenticate", 'Basic realm="x"')])
        self._answer(h, op, query, [])

    def _answer(self, h, op, query, headers) -> None:
        with self._lock:
            self.asked.append((op, query))
            self.active += 1
            self.most_at_once = max(self.most_at_once, self.active)
            failing = self.fail > 0 and op != "about"
            if failing:
                self.fail -= 1
        try:
            if failing:
                return self._send(h, 500)
            if op == "about":
                doc = {"meta": {"ver": "3.0"}, "cols": [], "rows": [self.about()]}
                return self._send(
                    h,
                    200,
                    json.dumps(doc).encode(),
                    [("Content-Type", "application/json"), *headers],
                )
            if op == "read":
                if query.get("filter") == "not a filter":
                    return self._grid(
                        h, [], {"err": self.marker(), "dis": "sys::ParseErr: bad filter"}
                    )
                rows = self.records[: int(query.get("limit") or 10**9)]
                return self._grid(h, rows)
            if op == "hisRead":
                ident = query["id"].lstrip("@")
                if ident not in self.history:
                    return self._grid(h, [], {"err": self.marker(), "dis": f"no history: {ident}"})
                a, _, b = query["range"].partition(",")
                if "T" in a:
                    if self.times_refused:
                        return self._grid(h, [], {"err": self.marker(), "dis": "bad range"})
                    start = dt.datetime.fromisoformat(a.split(" ")[0].replace("Z", "+00:00"))
                    end = dt.datetime.fromisoformat(b.split(" ")[0].replace("Z", "+00:00"))
                else:
                    start = dt.datetime.fromisoformat(a).replace(tzinfo=dt.UTC)
                    end = dt.datetime.fromisoformat(b).replace(tzinfo=dt.UTC) + dt.timedelta(days=1)
                rows = [
                    {"ts": self.time(ts), "val": self.value(v)}
                    for ts, v in self.history[ident]
                    if start < ts <= end
                ]
                return self._grid(h, rows, {"id": self.ref(ident)})
            return self._send(h, 404)
        finally:
            with self._lock:
                self.active -= 1

    def value(self, v):
        if isinstance(v, tuple):
            return self.num(*v)
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            return self.num(v)
        return v if not isinstance(v, str) or self.form != "text" else "s:" + v

    def about(self) -> dict:
        return {
            "productName": "Station",
            "productVersion": "4.14",
            "moduleName": "nhaystack",
            "moduleVersion": "3.2.0",
            "tz": "Los_Angeles",
            "productUri": "u:http://example.org/" if self.form == "text" else "x",
        }

    def his(self, name: str) -> int:
        return sum(1 for op, q in self.asked if op == "hisRead" and q["id"] == "@" + name)


def _controller_points(st: Station) -> None:
    """Two points as a controller's Haystack service lists them: no site or
    equipment of their own, a place in the controller's tree."""
    st.records = [
        {
            "id": st.ref(FLOW, "AirFlow"),
            "dis": "AirFlow",
            "navName": "AirFlow",
            "point": st.marker(),
            "his": st.marker(),
            "cur": st.marker(),
            "kind": "Number",
            "unit": "cfm",
            "tz": "Los_Angeles",
            "curVal": st.num(499.2, "cfm"),
            "axSlotPath": "slot:/Drivers/Net/Floor1/VAV_101/points/AirFlow",
            "axType": "control:NumericWritable",
            "discharge": st.marker(),
            "air": st.marker(),
        },
        {
            "id": st.ref(ALARM, "Alarm"),
            "navName": "Alarm",
            "point": st.marker(),
            "his": st.marker(),
            "kind": "Bool",
            "enum": "Normal,Alarm",
            "tz": "Los_Angeles",
            "axSlotPath": "slot:/Drivers/Net/Floor1/VAV_101/points/Alarm",
        },
    ]


@pytest.fixture
def station():
    st = Station("station")
    _controller_points(st)
    yield st
    st.close()


def _quarter_hours(start: dt.datetime, n: int, first: float = 500.0):
    return [(start + dt.timedelta(minutes=15 * i), (first + i, "cfm")) for i in range(n)]


# --- the client: values and signing in ---------------------------------------------------


def test_both_forms_of_an_answer_are_read_as_the_same_values():
    text = {
        "n": "n:72.5 °F",
        "plain": "n:11.0",
        "r": "r:C.A.B Air Flow",
        "m": "m:",
        "t": "t:2026-12-14T00:15:00.006-08:00 Los_Angeles",
        "s": "s:n:not a number",
        "bare": "ok",
        "na": "z:",
        "b": True,
        "odd": "q:what",
    }
    kinds = {
        "n": {"_kind": "number", "val": 72.5, "unit": "°F"},
        "plain": 11.0,
        "r": {"_kind": "ref", "val": "C.A.B", "dis": "Air Flow"},
        "m": {"_kind": "marker"},
        "t": {"_kind": "dateTime", "val": "2026-12-14T00:15:00.006-08:00", "tz": "Los_Angeles"},
        "s": "n:not a number",
        "bare": "ok",
        "na": {"_kind": "na"},
        "b": True,
        "odd": {"_kind": "from the future"},
    }
    a = {k: hc.decode(v) for k, v in text.items()}
    assert a["n"] == hc.Num(72.5, "°F") and a["plain"] == hc.Num(11.0)
    assert a["r"] == hc.Ref("C.A.B", "Air Flow") and a["m"] is True and a["b"] is True
    assert a["t"] == dt.datetime(2026, 12, 14, 8, 15, 0, 6000, tzinfo=dt.UTC)
    assert a["s"] == "n:not a number" and a["bare"] == "ok" and hc.is_na(a["na"])
    b = {k: hc.decode(v) for k, v in kinds.items()}
    for name in ("n", "plain", "r", "m", "t", "bare", "b"):
        assert a[name] == b[name], name
    assert hc.is_na(b["na"]) and b["odd"] is None
    # an answer that says the server could not is an error with the server's words
    with pytest.raises(hc.ServerSaid, match="no history"):
        hc.read_grid(json.dumps({"meta": {"err": "m:", "dis": "no history"}, "rows": []}))
    with pytest.raises(hc.HaystackError, match="did not answer in JSON"):
        hc.read_grid("<html>Sign in</html>")


@pytest.mark.parametrize(
    ("mode", "form", "way"),
    [
        ("station", "text", "station"),
        ("haystack", "kinds", "haystack"),
        ("basic", "text", "basic"),
        ("open", "text", "none"),
    ],
)
def test_a_server_is_signed_in_to_the_way_it_signs_in(mode, form, way):
    st = Station(mode, form)
    try:
        _controller_points(st)
        now = dt.datetime.now(dt.UTC).replace(microsecond=0)
        st.history[FLOW] = _quarter_hours(now - dt.timedelta(hours=1), 4)
        user = None if mode == "open" else USER
        client = hc.Client(st.uri, user, PASSWORD, "basic" if mode == "basic" else "auto")
        assert client.login() == way
        assert client.about()["moduleName"] == "nhaystack"
        (flow, alarm) = client.read("point and his", 5)
        assert flow["id"] == hc.Ref(FLOW, "AirFlow") and flow["curVal"] == hc.Num(499.2, "cfm")
        assert alarm["kind"] == "Bool" and alarm["his"] is True
        rows = client.his_read(FLOW, hc.since_range(now - dt.timedelta(hours=2), now))
        assert [v for _, v in rows] == [500.0, 501.0, 502.0, 503.0]
        assert rows[0][0] == now - dt.timedelta(hours=1)
        # the password never crosses the wire unless the person chose basic
        assert st.asked[-1][0] == "hisRead"
        # a session the server forgot is signed in to again, once
        st.sessions.clear()
        if mode != "open":
            assert client.about()["productName"] == "Station"
        if mode in ("station", "haystack"):
            wrong = hc.Client(st.uri, USER, "not it")
            with pytest.raises(hc.SignInRefused):
                wrong.login()
            unknown = hc.Client(st.uri, "nobody", PASSWORD)
            with pytest.raises(hc.SignInRefused):
                unknown.login()
    finally:
        st.close()


def test_a_server_that_is_not_there_or_not_haystack_says_so_in_words():
    with pytest.raises(hc.HaystackError, match="cannot be reached"):
        hc.Client("http://127.0.0.1:9", USER, PASSWORD, timeout=2).login()
    with pytest.raises(hc.HaystackError, match="starts with https"):
        hc.Client("ftp://host/haystack")
    st = Station("open")
    try:
        with pytest.raises(hc.HaystackError, match="has nothing at"):
            hc.Client(st.base + "/elsewhere").about()
    finally:
        st.close()


# --- a record as a point -----------------------------------------------------------------


def test_a_point_is_placed_by_what_the_server_says_it_belongs_to():
    st = Station("open")
    st.close()
    _controller_points(st)
    flow, alarm = (haystack.to_point({k: hc.decode(v) for k, v in r.items()}) for r in st.records)
    assert flow == {
        "id": FLOW,
        "name": "AirFlow",
        "group": "Drivers/Net/Floor1",
        "group_path": ["Drivers", "Net", "Floor1"],
        "kind": "number",
        "unit": "cfm",
        "attributes": {
            "equip": "VAV_101",
            "tz": "Los_Angeles",
            "path": "slot:/Drivers/Net/Floor1/VAV_101/points/AirFlow",
            "tags": ["air", "discharge"],
        },
    }
    assert (alarm["kind"], alarm["unit"], alarm["attributes"]["enum"]) == (
        "bool",
        None,
        "Normal,Alarm",
    )
    # a server that models sites and equipment: those, by their names
    rec = {
        "id": hc.Ref(KW, "AHU-4 SF kW"),
        "navName": "SF kW",
        "kind": "Number",
        "curVal": hc.Num(16.5, "kW"),
        "siteRef": hc.Ref("s1", "Campus"),
        "buildingRef": hc.Ref("b1", "Gateway"),
        "equipRef": hc.Ref("e1", "Air Handler 04"),
        "sensor": True,
    }
    # 0.34.2: where it is, level by level: the site, the building, the floor, as far as it says
    p = haystack.to_point(rec)
    assert (p["group"], p["attributes"]["equip"], p["unit"]) == (
        "Campus / Gateway",
        "Air Handler 04",
        "kW",
    )
    assert p["group_path"] == ["Campus", "Gateway"]
    floor = haystack.to_point({**rec, "floorRef": hc.Ref("f1", "Floor 1A")})
    assert floor["group_path"] == ["Campus", "Gateway", "Floor 1A"]
    # a place tag chosen by a person starts there; another tag, or several, are just those
    assert haystack.to_point(rec, "buildingRef")["group_path"] == ["Gateway"]
    assert haystack.to_point(rec, "equipRef")["group"] == "Air Handler 04"
    assert haystack.to_point(rec, "buildingRef, siteRef")["group"] == "Gateway / Campus"
    # a controller that tags nothing: the folders it keeps the device in
    kept = haystack.to_point(
        {"id": hc.Ref("C.x"), "axSlotPath": "slot:/Drivers/Net/B1/Floor2/VAV_7/points/Flow"}
    )
    assert (kept["group"], kept["group_path"], kept["attributes"]["equip"]) == (
        "Drivers/Net/B1/Floor2",
        ["Drivers", "Net", "B1", "Floor2"],
        "VAV_7",
    )
    assert haystack.to_point({"dis": "no id"}) is None
    # names a controller wrote with its own escapes, and points in a folder under points
    assert haystack._from_path("slot:/Drivers/N/AHU$201/points/Fans/SF$20Cmd") == (
        "Drivers/N",
        "AHU 1",
    )
    assert haystack._from_path("slot:/Logic/Calc") == ("", "Logic")


# --- a person's side -----------------------------------------------------------------------


@pytest.fixture
def key(world, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setenv(keystore.KEY_FILE_VAR, str(tmp_path / "keys" / "master.key"))
    monkeypatch.delenv("CREDENTIALS_DIRECTORY", raising=False)
    assert creds.init_key(world["db"], actor="test").ok
    return world


@pytest.fixture
def source(key, station):
    """The world, and a Haystack source `plant1` that reads the stand-in."""
    db = key["db"]
    _clear(db)
    assert creds.set_credential(db, "station", PASSWORD, username=USER, source_kind="haystack").ok
    r = haystack.add_haystack_source(
        db, "plant1", station.uri, "Plant controller", credential="station", pause_ms=0,
        by="sam", commit=True,
    )  # fmt: skip
    assert r.ok and r.committed, r.problems
    _days(db)
    with db.cursor() as cur:
        cur.execute("select id::text from acquisition_node where code = 'plant1'")
        key["nid"] = cur.fetchone()[0]
    db.rollback()
    key["station"] = station
    yield key
    db.rollback()
    _clear(db)


def _one(db):
    return haystack.haystack_sources(db).sources[0]


def _cfg(db):
    (cfg,) = haystack.read_config(db)
    return cfg


def _worker(w) -> haystack_reader.Worker:
    """A worker, turned by hand: a test says when it works."""
    from tests.conftest import TEST_URL

    return haystack_reader.Worker(_cfg(w["db"]), TEST_URL)


def _learn(w, worker=None):
    db = w["db"]
    assert sync.ask_points(db, "plant1", by="sam", commit=True).ok
    worker = worker or _worker(w)
    worker._turn(db)
    return worker


def _level(w, worker, tries=60):
    """Rounds until no bound point is behind: what the loop does by itself,
    a round after another while any is."""
    for _ in range(tries):
        worker.next_round = 0
        worker._turn(w["db"])
        if worker.client is None or _one(w["db"]).behind == 0:
            return
    raise AssertionError("still behind")


def _days(db, days=2):
    """How far back Postgres keeps samples: how far back a new point is read."""
    with db.cursor() as cur:
        cur.execute(
            "insert into setting (key, value) values ('publish.sample_days', %s) "
            "on conflict (key) do update set value = excluded.value",
            (str(days),),
        )
    db.commit()


def _bind(w, name="AirFlow", cls=ZAT):
    cp = {p.name: p.id for p in ops.learned_points(w["db"], "Drivers/Net/Floor1").points}
    r = ops.bind_points(
        w["db"], w["vav"], [{"point": cp[name], "brick_class": cls}], by="sam", commit=True
    )
    assert r.committed, r.problems
    return r.points[0].id


def _samples_of(db, point):
    with db.cursor() as cur:
        cur.execute("select ts, value_num from sample where point_id = %s order by ts", (point,))
        rows = cur.fetchall()
    db.rollback()
    return rows


def test_adding_a_source_is_a_dry_run_until_it_is_meant(key):
    db = key["db"]
    dry = haystack.add_haystack_source(db, "two", "https://10.0.0.5/haystack")
    assert dry.ok and not dry.committed and haystack.haystack_sources(db).sources == []
    made = haystack.add_haystack_source(db, "two", "https://10.0.0.5/haystack/", commit=True)
    assert made.committed
    s = _one(db)
    assert (s.uri, s.sign_in, s.learn_filter, s.group_tag) == (
        "https://10.0.0.5/haystack", "auto", "point and his", "siteRef",
    )  # fmt: skip
    assert (s.every_s, s.pause_ms, s.status, s.credential) == (900, 250, "no reader", None)
    again = haystack.add_haystack_source(db, "two", "https://10.0.0.5/haystack", commit=True)
    assert "already exists" in again.problems[0]


def test_what_a_person_gives_is_checked(source):
    db = source["db"]
    for given, why in (
        ({"uri": "10.0.0.5/haystack"}, "the address is where"),
        ({"uri": "https://sam:pw@host/haystack"}, "holds no login"),
        ({"sign_in": "magic"}, "sign_in is one of"),
        ({"credential": "nobody"}, "no login named"),
        ({"learn_filter": "  "}, "the filter is"),
        ({"group_tag": "site ref"}, "one tag's name"),
        ({"group_tag": "a,b,c,d,e,f,g"}, "one tag's name"),
        ({"every_s": 5}, "60 to 86400"),
        ({"pause_ms": -1}, "0 to 60000"),
    ):
        r = haystack.set_haystack_source(db, "plant1", **given, commit=True)
        assert not r.ok and not r.committed and why in r.problems[0], given
    assert creds.set_credential(db, "broker", "x", username="u", source_kind="mqtt").ok
    r = haystack.set_haystack_source(db, "plant1", credential="broker", commit=True)
    assert "is a mqtt login" in r.problems[0]
    assert "no Haystack source" in haystack.set_haystack_source(db, "nope").problems[0]
    assert not haystack.add_haystack_source(db, "Bad Code", "https://h/haystack").ok
    # a login a source signs in with is not removed from under it
    gone = creds.remove_credential(db, "station", commit=True)
    assert not gone.ok and "the Haystack source plant1 signs in with" in gone.problems[0]


def test_a_source_is_changed_and_only_what_is_given_changes(source):
    db = source["db"]
    before = _one(db)
    r = haystack.set_haystack_source(
        db, "plant1", label="Plant", every_s=300, group_tag="buildingRef", commit=True
    )
    assert r.committed and r.label == "Plant"
    s = _one(db)
    assert (s.label, s.every_s, s.group_tag) == ("Plant", 300, "buildingRef")
    assert (s.uri, s.credential, s.pause_ms) == (before.uri, "station", 0)
    assert haystack.set_haystack_source(db, "plant1", credential="", enabled=False, commit=True).ok
    s = _one(db)
    assert (s.credential, s.enabled, s.status) == (None, False, "off")
    assert haystack.read_config(db) == []  # a source that is off is not read


def test_the_reader_is_given_the_login_and_nobody_else_is(source):
    db = source["db"]
    cfg = _cfg(db)
    assert (cfg.username, cfg.password, cfg.problem) == (USER, PASSWORD, None)
    assert PASSWORD not in repr(haystack.haystack_sources(db).to_dict())
    assert PASSWORD not in repr(haystack.check(db, "plant1").to_dict())


def test_check_signs_in_reads_a_little_and_writes_nothing(source):
    db, st = source["db"], source["station"]
    now = dt.datetime.now(dt.UTC).replace(microsecond=0)
    st.history[FLOW] = _quarter_hours(now - dt.timedelta(hours=2), 8)
    got = haystack.check(db, "plant1")
    assert got.ok and got.connected and got.signed_in_as == "station"
    assert got.server["moduleName"] == "nhaystack" and "productUri" not in got.server
    assert [p["name"] for p in got.points] == ["AirFlow", "Alarm"]
    assert got.history["point"] == "AirFlow" and got.history["samples"] == 8
    assert [op for op, _ in st.asked] == ["about", "read", "hisRead"]
    assert st.asked[1][1] == {"filter": "point and his", "limit": "3"}
    s = _one(db)
    assert (s.points, s.samples, s.status) == (0, 0, "no reader")
    # a wrong password is said as that, not as a server that is down
    assert creds.set_credential(db, "station", "wrong", username=USER, source_kind="haystack").ok
    bad = haystack.check(db, "plant1")
    assert not bad.ok and "refused the user name or password" in bad.problems[0]
    assert "no Haystack source" in haystack.check(db, "nope").problems[0]


# --- learning and reading --------------------------------------------------------------------


def test_nothing_is_read_until_a_person_asks_and_then_only_what_is_bound(source):
    db, st = source["db"], source["station"]
    now = dt.datetime.now(dt.UTC).replace(microsecond=0)
    st.history[FLOW] = _quarter_hours(now - dt.timedelta(hours=3), 12)
    st.history[ALARM] = [(now - dt.timedelta(hours=1), True)]
    worker = _worker(source)
    worker._turn(db)
    # signed in, and no more: no point list was asked for, and no history
    assert [op for op, _ in st.asked] == ["about"]
    s = _one(db)
    assert (s.status, s.signed_in_as, s.points) == ("connected", "station", 0)
    assert s.server == "Station 4.14, nhaystack 3.2.0"

    _learn(source, worker)
    assert [op for op, _ in st.asked] == ["about", "read"]
    assert st.asked[1][1]["filter"] == "point and his"
    s = _one(db)
    assert (s.groups, s.points, s.bound_points, s.learn_asked_at) == (1, 2, 0, None)
    assert s.learned_at is not None and not s.learning
    # on Bind it is a sync source's tree: where the controller keeps it, the equipment, its points
    (src,) = sync.sync_sources(db).sources
    assert (src.code, src.via) == ("plant1", "haystack")
    tree = sync.sync_tree(db, "plant1")
    assert [x["name"] for x in tree.sites] == ["Drivers/Net/Floor1"]
    # 0.34.2: its levels are kept beside its name, so the page opens it folder by folder
    assert tree.sites[0]["path"] == ["Drivers", "Net", "Floor1"]
    site = tree.sites[0]["id"]
    assert [e["name"] for e in sync.sync_tree(db, "plant1", site).equips] == ["VAV_101"]
    points = sync.sync_tree(db, "plant1", site, "VAV_101").points
    assert [(p.name, p.kind, p.unit) for p in points] == [
        ("AirFlow", "number", "cfm"),
        ("Alarm", "bool", None),
    ]
    conn = next(x for x in ops.connections(db).connections if x.kind == "sync")
    assert conn.status == "ok" and "none of its points is bound" in conn.status_detail
    assert st.his(FLOW) == 0 and st.his(ALARM) == 0

    point = _bind(source)
    _level(source, worker)
    got = _samples_of(db, point)
    assert len(got) == 12 and got[0] == (now - dt.timedelta(hours=3), 500.0)
    assert got[-1] == (now - dt.timedelta(minutes=15), 511.0)
    # the point nobody bound was not asked for
    assert st.his(ALARM) == 0
    s = _one(db)
    assert (s.bound_points, s.samples, s.status) == (1, 12, "connected")
    assert s.cycle_at is not None and s.requests == st.his(FLOW) and s.cycle_points == 1
    conn = next(x for x in ops.connections(db).connections if x.kind == "sync")
    assert conn.status == "ok" and "the history of its bound points is read" in conn.status_detail


def test_a_point_far_behind_catches_up_a_day_a_request(source, monkeypatch):
    db, st = source["db"], source["station"]
    now = dt.datetime.now(dt.UTC).replace(microsecond=0)
    # history for the last three days, with the second of them empty
    st.history[FLOW] = [
        (now - dt.timedelta(days=3) + dt.timedelta(hours=1), 1.0),
        (now - dt.timedelta(days=3) + dt.timedelta(hours=2), 2.0),
        (now - dt.timedelta(hours=5), 3.0),
        (now - dt.timedelta(minutes=10), 4.0),
    ]
    worker = _learn(source)
    point = _bind(source)
    _days(db, 3)  # what Postgres keeps decides how far back a new point is read
    asked = []
    real = haystack.read_history

    def spy(client, ident, start, end, by_day=False):
        asked.append((start, end))
        return real(client, ident, start, end, by_day)

    monkeypatch.setattr(haystack, "read_history", spy)
    _level(source, worker)  # a round a turn, each a request a point, until it is level
    assert [v for _, v in _samples_of(db, point)] == [1.0, 2.0, 3.0, 4.0]
    # no request asked for more than a day, and none went back over a day already taken
    assert all(end - start <= dt.timedelta(days=1) for start, end in asked)
    assert all(b[0] >= a[0] for a, b in zip(asked, asked[1:], strict=False))
    assert 4 <= len(asked) <= 6
    assert worker.next_round > time.monotonic() + 800  # level: it waits for its own pace
    # level: the next round asks only for what is newer than the newest sample
    asked.clear()
    worker.next_round = 0
    worker._turn(db)
    ((start, end),) = asked
    assert start == now - dt.timedelta(minutes=10) and end - start < dt.timedelta(minutes=11)
    s = _one(db)
    assert (s.behind, s.samples) == (0, 4)


def test_history_that_arrives_late_is_still_taken(source):
    """A server that gathers history from controllers fills a day in after
    the day: an empty answer for a recent day does not move the point on."""
    db, st = source["db"], source["station"]
    now = dt.datetime.now(dt.UTC).replace(microsecond=0)
    st.history[FLOW] = [(now - dt.timedelta(hours=30), 1.0)]
    worker = _learn(source)
    point = _bind(source)
    _level(source, worker)
    assert [v for _, v in _samples_of(db, point)] == [1.0]
    st.history[FLOW] += [(now - dt.timedelta(hours=20), 2.0), (now - dt.timedelta(hours=1), 3.0)]
    worker.catching_up = False  # the next round at the source's own pace
    _level(source, worker)
    assert [v for _, v in _samples_of(db, point)] == [1.0, 2.0, 3.0]


def test_a_server_that_takes_only_days_is_asked_for_days(source):
    db, st = source["db"], source["station"]
    st.times_refused = True
    now = dt.datetime.now(dt.UTC).replace(microsecond=0)
    st.history[FLOW] = _quarter_hours(now - dt.timedelta(hours=2), 8)
    worker = _learn(source)
    point = _bind(source)
    _level(source, worker)
    assert len(_samples_of(db, point)) == 8 and worker.by_day
    ranges = [q["range"] for op, q in st.asked if op == "hisRead"]
    assert "T" in ranges[0] and all("T" not in r for r in ranges[1:])
    # nothing outside what was asked for is written twice or at all
    worker.next_round = 0
    worker._turn(db)
    assert len(_samples_of(db, point)) == 8


def test_a_point_the_server_will_not_read_does_not_stop_the_others(source):
    db, st = source["db"], source["station"]
    now = dt.datetime.now(dt.UTC).replace(microsecond=0)
    st.history[ALARM] = [
        (now - dt.timedelta(hours=1), True),
        (now - dt.timedelta(minutes=5), False),
    ]
    worker = _learn(source)
    flow, alarm = _bind(source), _bind(source, "Alarm", ZSP)
    _level(source, worker)  # FLOW has no history on the server: it says so, for that point
    with db.cursor() as cur:
        cur.execute("select value_string from volttron.data order by ts")
        assert [v for (v,) in cur.fetchall()] == ["true", "false"]
        cur.execute(
            "select u.last_error from haystack_cursor u join connection_point cp "
            "on cp.id = u.connection_point_id where cp.external_id = %s",
            (FLOW,),
        )
        assert "no history" in cur.fetchone()[0]
    db.rollback()
    s = _one(db)
    assert s.status == "connected" and s.failed >= 1 and flow and alarm


def test_a_server_that_stops_answering_is_let_be_and_tried_again(source, monkeypatch):
    db, st = source["db"], source["station"]
    now = dt.datetime.now(dt.UTC).replace(microsecond=0)
    st.history[FLOW] = _quarter_hours(now - dt.timedelta(hours=1), 4)
    worker = _learn(source)
    point = _bind(source)
    monkeypatch.setattr(haystack_reader, "GIVE_UP_AFTER", 1)
    rests = []
    monkeypatch.setattr(worker, "_rest", rests.append)
    st.fail = 5
    worker.next_round = 0
    worker._turn(db)
    s = _one(db)
    assert s.status == "not connected" and "no answer to 1 requests in a row" in s.last_error
    assert _samples_of(db, point) == [] and worker.client is None
    conn = next(x for x in ops.connections(db).connections if x.kind == "sync")
    assert conn.status == "fail" and "not signed in to the server" in conn.status_detail
    # it is not tried again at once
    before = len(st.asked)
    worker._turn(db)
    assert len(st.asked) == before
    st.fail = 0
    worker.next_try = 0
    _level(source, worker)
    assert len(_samples_of(db, point)) == 4 and _one(db).status == "connected"


def test_a_slow_answer_lengthens_the_pause_and_quick_ones_shorten_it(source, monkeypatch):
    db, st = source["db"], source["station"]
    now = dt.datetime.now(dt.UTC).replace(microsecond=0)
    st.history[FLOW] = _quarter_hours(now - dt.timedelta(hours=1), 4)
    st.history[ALARM] = [(now - dt.timedelta(hours=1), True)]
    assert haystack.set_haystack_source(db, "plant1", pause_ms=200, commit=True).ok
    worker = _learn(source)
    _bind(source), _bind(source, "Alarm", ZSP)
    _level(source, worker)
    worker.catching_up = False
    rests = []
    monkeypatch.setattr(worker, "_rest", rests.append)
    monkeypatch.setattr(haystack_reader, "SLOW", -1.0)  # every answer is a slow one
    worker.next_round = 0
    worker._turn(db)
    assert rests == [1.0, 2.0] and _one(db).pause_in_use_ms == 2000
    monkeypatch.setattr(haystack_reader, "SLOW", 3.0)
    rests.clear()
    for _ in range(3):
        worker.next_round = 0
        worker._turn(db)
    assert rests[:4] == [1.0, 0.5, 0.25, 0.2] and min(rests) == 0.2
    # one request at a time, always
    assert st.most_at_once == 1


def test_a_learn_lists_the_whole_server_and_marks_what_is_gone(source):
    db, st = source["db"], source["station"]
    worker = _learn(source)
    point = _bind(source)
    st.records = st.records[1:]  # the bound point is no longer on the server
    _learn(source, worker)
    s = _one(db)
    assert (s.points, s.bound_points) == (1, 1)  # missing, never deleted: the binding stands
    assert point
    # a point that is gone is not asked for
    before = st.his(FLOW)
    worker.next_round = 0
    worker._turn(db)
    assert st.his(FLOW) == before
    # a filter the server will not read ends the learn with the server's words
    assert haystack.set_haystack_source(db, "plant1", learn_filter="not a filter", commit=True).ok
    worker.tune(_cfg(db))
    _learn(source, worker)
    s = _one(db)
    assert "bad filter" in s.learn_error and s.learn_asked_at is None and s.points == 1


def test_a_haystack_source_is_a_sync_source_with_no_sender(source):
    db = source["db"]
    for refused in (
        sync.renew_sync_token(db, "plant1", commit=True),
        sync.set_sync_source(db, "plant1", "x", commit=True),
    ):
        assert not refused.ok and "is a Haystack source" in refused.problems[0]
    assert sync.ask_points(db, "plant1", commit=True).ok  # Learn is its own reader's
    assert sync.add_sync_source(db, "hist", commit=True).ok
    assert {x.code: x.via for x in sync.sync_sources(db).sources} == {
        "hist": "sender",
        "plant1": "haystack",
    }
    r = haystack.set_haystack_source(db, "hist", every_s=60, commit=True)
    assert "not a Haystack source" in r.problems[0]


# --- the loop --------------------------------------------------------------------------------


def _until(what, tries=100):
    for _ in range(tries):
        if what():
            return
        time.sleep(0.1)
    raise AssertionError("did not happen")


def test_the_reader_reads_by_itself_and_only_one_reads(source, monkeypatch):
    from tests.conftest import TEST_URL

    db, st = source["db"], source["station"]
    now = dt.datetime.now(dt.UTC).replace(microsecond=0)
    st.history[FLOW] = _quarter_hours(now - dt.timedelta(hours=1), 4)
    monkeypatch.setattr(haystack_reader, "EVERY", 0.2)
    monkeypatch.setattr(haystack_reader, "WAIT", 0.2)
    stop, other = threading.Event(), threading.Event()
    first = threading.Thread(target=haystack_reader.run, args=(TEST_URL, 0.2, stop))
    second = threading.Thread(target=haystack_reader.run, args=(TEST_URL, 0.2, other))
    first.start()
    try:
        _until(lambda: _one(db).status == "connected")
        second.start()
        assert sync.ask_points(db, "plant1", by="sam", commit=True).ok
        _until(lambda: _one(db).points == 2)
        point = _bind(source)
        assert haystack.set_haystack_source(db, "plant1", every_s=60, commit=True).ok
        _until(lambda: len(_samples_of(db, point)) == 4)
        assert sum(1 for op, _ in st.asked if op == "read") == 1
        assert st.most_at_once == 1
        # switched off: it stops asking
        assert haystack.set_haystack_source(db, "plant1", enabled=False, commit=True).ok
        time.sleep(1.0)
        quiet = len(st.asked)
        time.sleep(1.0)
        assert len(st.asked) == quiet and _one(db).status == "off"
        # the first goes: the one that waited takes over
        assert haystack.set_haystack_source(db, "plant1", enabled=True, commit=True).ok
        stop.set()
        first.join(timeout=15)
        assert not first.is_alive()
        _until(lambda: len(st.asked) > quiet and _one(db).status == "connected", tries=200)
    finally:
        stop.set()
        other.set()
        first.join(timeout=15)
        if second.is_alive() or second.ident:
            second.join(timeout=15)


def test_the_web_app_starts_the_reader_and_stops_it(source, monkeypatch):
    from fastapi.testclient import TestClient

    from plenum.web import build_app
    from tests.conftest import TEST_URL

    def named():
        return [t for t in threading.enumerate() if t.name == "plenum-haystack"]

    db = source["db"]
    monkeypatch.setenv("PLENUM_DIAGNOSTICS", "off")
    with TestClient(build_app(TEST_URL)):
        assert named() == []  # switched off (tests/conftest.py)
    monkeypatch.setenv("PLENUM_HAYSTACK", "on")
    with TestClient(build_app(TEST_URL)):
        (thread,) = named()
        _until(lambda: _one(db).status == "connected", tries=150)
    thread.join(timeout=15)
    assert not thread.is_alive()


def test_the_screens_the_tools_and_the_shell_do_the_same(source, capsys, monkeypatch):
    import anyio
    from mcp import Client

    from plenum import cli
    from plenum.mcp_server import ADMIN_TOOLS, build_server
    from plenum.web import build_app
    from tests.conftest import TEST_URL, signed_in

    db, st = source["db"], source["station"]
    now = dt.datetime.now(dt.UTC).replace(microsecond=0)
    st.history[FLOW] = _quarter_hours(now - dt.timedelta(hours=1), 4)
    _learn(source)
    with signed_in(build_app(TEST_URL), "viewer") as viewer:
        (s,) = viewer.get("/api/haystack-sources").json()["sources"]
        assert (s["code"], s["points"], s["credential"]) == ("plant1", 2, "station")
        assert PASSWORD not in repr(s)
        assert viewer.post("/api/haystack-sources/plant1/check").status_code == 403
    body = {"code": "two", "uri": "https://10.0.0.5/haystack", "commit": True}
    with signed_in(build_app(TEST_URL), "operator") as operator:
        assert operator.post("/api/haystack-sources", json=body).status_code == 403
        assert (
            operator.post("/api/haystack-sources/plant1", json={"every_s": 60}).status_code == 403
        )
    with signed_in(build_app(TEST_URL), "admin") as admin:
        dry = admin.post("/api/haystack-sources", json={**body, "commit": False}).json()
        assert not dry["committed"] and not dry["problems"]
        assert admin.post("/api/haystack-sources", json=body).json()["committed"]
        set_ = admin.post(
            "/api/haystack-sources/two", json={"every_s": 3600, "pause_ms": 1000, "commit": True}
        ).json()
        assert set_["committed"]
        bad = admin.post("/api/haystack-sources/two", json={"every_s": 1, "commit": True}).json()
        assert bad["problems"] and not bad["committed"]
        got = admin.post("/api/haystack-sources/plant1/check").json()
        assert got["connected"] and got["history"]["samples"] == 4
        learn = admin.post("/api/sync-sources/plant1/learn", json={"commit": True}).json()
        assert learn["committed"]
    two = next(x for x in haystack.haystack_sources(db).sources if x.code == "two")
    assert (two.every_s, two.pause_ms) == (3600, 1000)

    async def tools():
        async with Client(build_server(TEST_URL)) as c:
            listed = {t.name: t for t in (await c.list_tools()).tools}
            assert listed["haystack_sources"].annotations.read_only_hint is True
            for name in ("add_haystack_source", "set_haystack_source"):
                assert listed[name].annotations.read_only_hint is False and name in ADMIN_TOOLS
            # the check writes nothing, but connects out with a stored login: an admin's
            assert listed["check_haystack_source"].annotations.read_only_hint is True
            assert "check_haystack_source" in ADMIN_TOOLS
            got = (await c.call_tool("haystack_sources", {})).structured_content
            assert sorted(x["code"] for x in got["sources"]) == ["plant1", "two"]
            dry = (
                await c.call_tool("add_haystack_source", {"code": "third", "uri": "https://h/x"})
            ).structured_content
            assert not dry["committed"] and not dry["problems"]
            off = (
                await c.call_tool(
                    "set_haystack_source", {"source": "two", "enabled": False, "commit": True}
                )
            ).structured_content
            assert off["committed"]
            tried = (
                await c.call_tool("check_haystack_source", {"source": "plant1"})
            ).structured_content
            assert tried["connected"] and tried["signed_in_as"] == "station"

    anyio.run(tools)
    monkeypatch.setenv("PLENUM_DATABASE_URL", TEST_URL)
    assert cli.main(["haystack", "list"]) == 0
    out = capsys.readouterr().out
    assert "plant1  Plant controller: connected" in out and "2 points in 1 groups" in out
    assert "two  two: off" in out and "(not encrypted)" in out and "login station" in out
    assert cli.main(["haystack", "check", "plant1"]) == 0
    out = capsys.readouterr().out
    assert "signed in to" in out and "the station way" in out and "last day: 4 samples" in out
    assert "point AirFlow (number, cfm) in Drivers/Net/Floor1 / VAV_101" in out
    assert cli.main(["haystack", "learn", "plant1"]) == 0
    assert "dry run" in capsys.readouterr().out
    assert cli.main(["haystack", "learn", "plant1", "--commit"]) == 0
    assert "asked plant1 for its point list" in capsys.readouterr().out
    assert cli.main(["haystack", "add", "fourth", "https://h/haystack"]) == 0
    assert "dry run" in capsys.readouterr().out
    assert cli.main(
        ["haystack", "add", "fourth", "http://h/api/x", "--sign-in", "haystack", "--filter",
         "point and his and sensor", "--group-tag", "buildingRef", "--every", "600", "--commit"]
    ) == 0  # fmt: skip
    assert "added Haystack source fourth" in capsys.readouterr().out
    assert (
        cli.main(["haystack", "set", "fourth", "--pause", "500", "--enabled", "off", "--commit"])
        == 0
    )
    capsys.readouterr()
    fourth = next(x for x in haystack.haystack_sources(db).sources if x.code == "fourth")
    assert (fourth.sign_in, fourth.learn_filter, fourth.group_tag) == (
        "haystack", "point and his and sensor", "buildingRef",
    )  # fmt: skip
    assert (fourth.every_s, fourth.pause_ms, fourth.enabled) == (600, 500, False)
    assert cli.main(["haystack", "add", "plant1", "https://h/x", "--commit"]) == 1
    assert cli.main(["haystack", "set", "nope", "--every", "60", "--commit"]) == 1
    assert cli.main(["haystack", "check", "nope"]) == 1
    # a sender's commands are not a Haystack source's
    assert cli.main(["sync", "token", "plant1", "--commit"]) == 1
