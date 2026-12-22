"""Alerts (0.25.0, docs/alerts.md): a Diagnostics warning, sent out of Plenum.

Diagnostics says what is over its line; this sends it to people who are not
looking at the page: to a webhook, by email, or both. An organization sends
email in its own way (0.47.0): through a mail server (SMTP), or through
Microsoft 365 with an app registration, over HTTPS, for a host the mail
server cannot be reached from. `EMAIL_WAYS` lists the ways. Each warning is told
twice and no more: when it has stood for `HOLD`, and when it has been gone
for `HOLD`. What was sent is kept (`alert`), so the page can show it.

Where alerts go is in the app's secrets file (`plenum.settings`), never in
the database. `plenum-web` calls `check` once a minute, after it has taken
the minute's figures; nothing else needs to run.
"""

from __future__ import annotations

import datetime as dt
import json
import re
import smtplib
import socket
import ssl
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, field
from email.message import EmailMessage
from email.utils import formatdate, make_msgid
from urllib.parse import urlparse

import psycopg

from plenum import __version__, settings
from plenum.ops import diagnostics
from plenum.ops.results import Result

HOLD = dt.timedelta(minutes=5)  # how long a warning stands, or is gone, before it is told
MAX_TRIES = 5  # sends of one notice before Plenum stops trying and shows why
KEEP_DAYS = 90
RECENT = 20  # alerts shown on the page
TIMEOUT_S = 10
_LOCK = 0x706C6E6D616C7274  # "plnmalrt": one sender at a time
SECURITY = ("starttls", "ssl", "none")


# --- where alerts go ------------------------------------------------------------------------------


@dataclass
class Config:
    webhook_url: str = ""
    email_to: list[str] = field(default_factory=list)
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_security: str = "starttls"
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_from: str = ""
    public_url: str = ""
    # how email is sent: a key of EMAIL_WAYS, or "webhook" for no email. Empty
    # (an install set up before 0.47.0): by what is filled in.
    send_by: str = ""
    m365_tenant: str = ""
    m365_client_id: str = ""
    m365_client_secret: str = ""
    m365_sender: str = ""

    @property
    def email_way(self) -> str:
        """The way email is sent; "" when none is picked."""
        if self.send_by:
            return self.send_by if self.send_by in EMAIL_WAYS else ""
        return next((k for k, w in EMAIL_WAYS.items() if getattr(self, w.first)), "")

    @property
    def way(self) -> str:
        """What the page shows as picked."""
        return self.email_way or (
            "webhook" if self.send_by == "webhook" or self.webhook_url else ""
        )

    def _missing(self) -> list[str]:
        way = EMAIL_WAYS.get(self.email_way)
        return [label for key, label in way.needs if not getattr(self, key)] if way else []

    @property
    def email(self) -> bool:
        return bool(self.email_to and self.email_way and not self._missing())

    @property
    def any(self) -> bool:
        return bool(self.webhook_url) or self.email

    def problems(self) -> list[str]:
        """What is half set, in words an admin can act on."""
        out = []
        if self.webhook_url and urlparse(self.webhook_url).scheme not in ("http", "https"):
            out.append("the webhook address must start with https:// or http://")
        if self.send_by and self.send_by != "webhook" and self.send_by not in EMAIL_WAYS:
            out.append(f"alerts are sent by one of: {', '.join([*EMAIL_WAYS, 'webhook'])}")
        elif self.send_by == "webhook" and not self.webhook_url:
            out.append("the webhook needs its address")
        elif self.email_way:
            if missing := self._missing():
                name = EMAIL_WAYS[self.email_way].name
                out.append(f"{name} still needs: {', '.join(missing)}")
            if not self.email_to:
                out.append("nobody is set to get the alerts: add an email address")
        elif self.email_to and self.send_by != "webhook":
            out.append("there are people to send to, and no way to send email is picked")
        if self.smtp_security not in SECURITY:
            out.append(f"mail security is one of: {', '.join(SECURITY)}")
        return out


def config(env: dict[str, str] | None = None) -> Config:
    env = settings.effective_env() if env is None else env
    get = lambda k: (env.get(k) or "").strip()  # noqa: E731
    security = get("PLENUM_SMTP_SECURITY").lower() or "starttls"
    default_port = {"ssl": 465, "none": 25}.get(security, 587)
    try:
        port = int(get("PLENUM_SMTP_PORT") or default_port)
    except ValueError:
        port = default_port
    return Config(
        webhook_url=get("PLENUM_ALERT_WEBHOOK_URL"),
        email_to=[a.strip() for a in get("PLENUM_ALERT_EMAIL_TO").split(",") if a.strip()],
        smtp_host=get("PLENUM_SMTP_HOST"),
        smtp_port=port,
        smtp_security=security,
        smtp_user=get("PLENUM_SMTP_USER"),
        smtp_password=get("PLENUM_SMTP_PASSWORD"),
        smtp_from=get("PLENUM_SMTP_FROM"),
        public_url=get("PLENUM_PUBLIC_URL").rstrip("/"),
        send_by=get("PLENUM_ALERT_SEND_BY").lower(),
        m365_tenant=get("PLENUM_M365_TENANT"),
        m365_client_id=get("PLENUM_M365_CLIENT_ID"),
        m365_client_secret=get("PLENUM_M365_CLIENT_SECRET"),
        m365_sender=get("PLENUM_M365_SENDER"),
    )


# --- sending --------------------------------------------------------------------------------------


@dataclass
class Notice:
    event: str  # "started" | "ended" | "test"
    warning_id: str
    text: str
    since: dt.datetime


def _host() -> str:
    return socket.gethostname()


def _lines(notices: list[Notice]) -> list[str]:
    out = []
    for n in notices:
        if n.event == "started":
            out.append(f"Started: {n.text}")
        elif n.event == "ended":
            out.append(f"Ended: {n.text} (it began {n.since:%Y-%m-%d %H:%M} UTC)")
        else:
            out.append(n.text)
    return out


def _subject(notices: list[Notice]) -> str:
    host = _host()
    if len(notices) == 1:
        n = notices[0]
        if n.event == "test":
            return f"Plenum on {host}: test alert"
        return f"Plenum on {host}: {'warning' if n.event == 'started' else 'ended'}: {n.text}"
    started = sum(1 for n in notices if n.event == "started")
    ended = sum(1 for n in notices if n.event == "ended")
    parts = []
    if started:
        parts.append(f"{started} warning{'s' if started != 1 else ''} started")
    if ended:
        parts.append(f"{ended} ended")
    return f"Plenum on {host}: {', '.join(parts)}"


def _body(cfg: Config, notices: list[Notice]) -> str:
    lines = _lines(notices)
    link = f"{cfg.public_url}/diagnostics" if cfg.public_url else "the Diagnostics page"
    lines += ["", f"Plenum {__version__} on {_host()}. See {link}."]
    return "\n".join(lines)


def payload(cfg: Config, notices: list[Notice]) -> dict:
    """What a webhook receives. `text` is the whole notice in words, which is
    what chat tools show; the rest is for a program."""
    return {
        "text": f"{_subject(notices)}\n{_body(cfg, notices)}"
        if len(notices) > 1
        else _body(cfg, notices),
        "source": "plenum",
        "host": _host(),
        "version": __version__,
        "url": f"{cfg.public_url}/diagnostics" if cfg.public_url else None,
        "alerts": [
            {
                "event": n.event,
                "id": n.warning_id,
                "text": n.text,
                "since": n.since.isoformat(),
            }
            for n in notices
        ],
    }


def send_webhook(cfg: Config, notices: list[Notice]) -> None:
    if urlparse(cfg.webhook_url).scheme not in ("http", "https"):
        raise ValueError("the webhook address must start with https:// or http://")
    req = urllib.request.Request(  # noqa: S310 - the scheme is checked above
        cfg.webhook_url,
        data=json.dumps(payload(cfg, notices)).encode("utf-8"),
        headers={"Content-Type": "application/json", "User-Agent": f"plenum/{__version__}"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT_S) as resp:  # noqa: S310
            resp.read(1024)
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"the webhook answered {exc.code} {exc.reason}") from exc
    except (urllib.error.URLError, OSError) as exc:
        reason = getattr(exc, "reason", exc)
        raise RuntimeError(f"the webhook could not be reached: {reason}") from exc


def _smtp_reason(cfg: Config, exc: smtplib.SMTPException | OSError) -> str:
    """Why the mail server did not take it, in words to act on."""
    at = f"{cfg.smtp_host}, port {cfg.smtp_port}"
    if isinstance(exc, smtplib.SMTPAuthenticationError):
        return "the mail server did not accept the user name or password"
    if isinstance(exc, smtplib.SMTPNotSupportedError):
        if cfg.smtp_security == "starttls":
            return "the mail server does not offer STARTTLS on this port: change Security or Port"
        return f"the mail server cannot do what was asked: {exc}"
    if isinstance(exc, smtplib.SMTPSenderRefused):
        return f"the mail server will not send from {exc.sender}: change the From address"
    if isinstance(exc, smtplib.SMTPRecipientsRefused):
        return f"the mail server will not send to {', '.join(exc.recipients)}"
    if isinstance(exc, ssl.SSLCertVerificationError):
        return f"the mail server's certificate is not one this server trusts: {exc.verify_message}"
    if isinstance(exc, ssl.SSLError):
        return "the secure connection failed: Security and Port may not go together"
    if isinstance(exc, socket.gaierror):
        return f"this server finds no mail server named {cfg.smtp_host}"
    if isinstance(exc, smtplib.SMTPServerDisconnected):
        return f"the mail server ({at}) closed the connection: check Security and Port"
    if isinstance(exc, smtplib.SMTPException):
        return f"the mail server answered: {exc}"
    return (
        f"this server can't reach your mail server ({at}): {exc.strerror or exc}. The "
        "network may block it from here, even when it works from other servers. Try another "
        "port, or another way to send"
    )


def _smtp(cfg: Config, notices: list[Notice]) -> None:
    msg = EmailMessage()
    msg["Subject"] = _subject(notices)
    msg["From"] = cfg.smtp_from or f"plenum@{_host()}"
    msg["To"] = ", ".join(cfg.email_to)
    msg["Date"] = formatdate(localtime=False)
    msg["Message-ID"] = make_msgid(domain=_host())
    msg.set_content(_body(cfg, notices))
    try:
        if cfg.smtp_security == "ssl":
            server: smtplib.SMTP = smtplib.SMTP_SSL(
                cfg.smtp_host,
                cfg.smtp_port,
                timeout=TIMEOUT_S,
                context=ssl.create_default_context(),
            )
        else:
            server = smtplib.SMTP(cfg.smtp_host, cfg.smtp_port, timeout=TIMEOUT_S)
        with server:
            if cfg.smtp_security == "starttls":
                server.starttls(context=ssl.create_default_context())
            if cfg.smtp_user:
                server.login(cfg.smtp_user, cfg.smtp_password)
            server.send_message(msg)
    except (smtplib.SMTPException, OSError) as exc:
        raise RuntimeError(_smtp_reason(cfg, exc)) from exc


# Microsoft 365 (0.47.0): the app registration signs in as itself (OAuth client
# credentials) and sends as one mailbox through Microsoft Graph. HTTPS only.
M365_LOGIN = "https://login.microsoftonline.com"
M365_GRAPH = "https://graph.microsoft.com"
_TENANT = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.-]*$")


def _post(url: str, data: bytes, headers: dict[str, str]) -> bytes:
    req = urllib.request.Request(  # noqa: S310 - https, from the constants above
        url,
        data=data,
        headers={"User-Agent": f"plenum/{__version__}", **headers},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=TIMEOUT_S) as resp:  # noqa: S310
        return resp.read(65536)


def _m365_error(exc: urllib.error.HTTPError) -> tuple[str, str]:
    """Microsoft's own code and first line for a refusal."""
    try:
        body = json.loads(exc.read(65536).decode("utf-8", "replace"))
    except (ValueError, OSError):
        return "", f"{exc.code} {exc.reason}"
    err = body.get("error") if isinstance(body, dict) else None
    if isinstance(err, dict):  # Graph
        return str(err.get("code") or ""), str(err.get("message") or "").split("\n")[0][:300]
    said = str(body.get("error_description") or err or "") if isinstance(body, dict) else ""
    found = re.search(r"AADSTS\d+", said)
    return found.group(0) if found else str(err or ""), said.splitlines()[0][:300] if said else ""


def _m365_login_reason(code: str, said: str) -> str:
    if code in ("AADSTS90002", "AADSTS900023"):
        return "Microsoft does not know this Tenant ID"
    if code == "AADSTS700016":
        return "Microsoft finds no app with this Application ID in your organization"
    if code == "AADSTS7000215":
        return (
            "Microsoft did not accept the client secret. Paste the secret's Value, not its "
            "Secret ID"
        )
    if code == "AADSTS7000222":
        return "the client secret has expired: make a new one in the app registration"
    return f"Microsoft refused the sign-in: {said or code}"


def _m365_send_reason(cfg: Config, status: int, code: str, said: str) -> str:
    if status in (401, 403):
        return (
            f"the app may not send as {cfg.m365_sender}. It needs the application permission "
            "Mail.Send, with admin consent, and any limit on its mailboxes must include this one"
        )
    if status == 404:
        return f"Microsoft 365 has no mailbox {cfg.m365_sender}"
    return f"Microsoft 365 did not send it: {said or code or status}"


def _m365(cfg: Config, notices: list[Notice]) -> None:
    if not _TENANT.match(cfg.m365_tenant):
        raise RuntimeError("the Tenant ID is an id or a domain name, with no spaces or slashes")
    try:
        try:
            got = _post(
                f"{M365_LOGIN}/{cfg.m365_tenant}/oauth2/v2.0/token",
                urllib.parse.urlencode(
                    {
                        "client_id": cfg.m365_client_id,
                        "client_secret": cfg.m365_client_secret,
                        "scope": f"{M365_GRAPH}/.default",
                        "grant_type": "client_credentials",
                    }
                ).encode("utf-8"),
                {"Content-Type": "application/x-www-form-urlencoded"},
            )
            token = json.loads(got)["access_token"]
        except urllib.error.HTTPError as exc:
            raise RuntimeError(_m365_login_reason(*_m365_error(exc))) from exc
        except (ValueError, KeyError, TypeError) as exc:
            raise RuntimeError("Microsoft's sign-in gave an answer Plenum cannot read") from exc
        message = {
            "subject": _subject(notices),
            "body": {"contentType": "Text", "content": _body(cfg, notices)},
            "toRecipients": [{"emailAddress": {"address": a}} for a in cfg.email_to],
        }
        try:
            _post(
                f"{M365_GRAPH}/v1.0/users/{urllib.parse.quote(cfg.m365_sender, safe='@')}/sendMail",
                json.dumps({"message": message, "saveToSentItems": False}).encode("utf-8"),
                {"Content-Type": "application/json", "Authorization": f"Bearer {token}"},
            )
        except urllib.error.HTTPError as exc:
            raise RuntimeError(_m365_send_reason(cfg, exc.code, *_m365_error(exc))) from exc
    except (urllib.error.URLError, OSError) as exc:
        reason = getattr(exc, "reason", exc)
        raise RuntimeError(
            f"this server can't reach Microsoft 365 ({reason}). It needs HTTPS (port 443) to "
            "login.microsoftonline.com and graph.microsoft.com"
        ) from exc


Sender = Callable[[Config, list["Notice"]], None]


@dataclass(frozen=True)
class EmailWay:
    """One way an organization sends email. Another one is a row in EMAIL_WAYS,
    its settings (`Config`, `plenum.settings.ALERT_FIELDS`) and a row in the
    page's list (ui/src/Alerts.tsx)."""

    name: str
    first: str  # the setting that says it is in use, on an install that picked none
    needs: tuple[tuple[str, str], ...]  # what must be filled in: Config's name, the page's
    send: Sender


EMAIL_WAYS: dict[str, EmailWay] = {
    "mail-server": EmailWay("a mail server", "smtp_host", (("smtp_host", "Mail server"),), _smtp),
    "microsoft365": EmailWay(
        "Microsoft 365",
        "m365_tenant",
        (
            ("m365_tenant", "Tenant ID"),
            ("m365_client_id", "Application ID"),
            ("m365_client_secret", "Client secret"),
            ("m365_sender", "Send as"),
        ),
        _m365,
    ),
}


def send_email(cfg: Config, notices: list[Notice]) -> None:
    EMAIL_WAYS[cfg.email_way].send(cfg, notices)


SENDERS: dict[str, Sender] = {"webhook": send_webhook, "email": send_email}


def _send(cfg: Config, notices: list[Notice], senders: dict[str, Sender]) -> list[str]:
    """Send to every place that is set. Returns what failed, in words; empty
    when each place took it."""
    failed = []
    for name, on in (("webhook", bool(cfg.webhook_url)), ("email", cfg.email)):
        if not on:
            continue
        try:
            senders[name](cfg, notices)
        except Exception as exc:  # noqa: BLE001 - a failed send is reported, never raised
            failed.append(f"{name} not sent: {exc}")
    return failed


# --- the check, once a minute ---------------------------------------------------------------------


@dataclass
class Checked(Result):
    action: str = "check_alerts"
    busy: bool = False
    standing: int = 0  # warnings over their line now
    sent: int = 0  # notices that went out
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems


def check(
    conn: psycopg.Connection,
    now: dt.datetime | None = None,
    cfg: Config | None = None,
    senders: dict[str, Sender] | None = None,
) -> Checked:
    """Bring `alert` in line with the warnings standing now, and send what is
    due. `cfg` and `senders` are for tests."""
    now = (now or dt.datetime.now(dt.UTC)).replace(microsecond=0)
    cfg = config() if cfg is None else cfg
    senders = SENDERS if senders is None else senders
    result = Checked()
    with conn.cursor() as cur:
        cur.execute("select pg_try_advisory_lock(%s)", (_LOCK,))
        locked = cur.fetchone()[0]
    conn.rollback()
    if not locked:
        result.busy = True
        return result
    try:
        standing = {w.id: w.text for w in diagnostics.warnings(conn, now=now).warnings}
        result.standing = len(standing)
        with conn.cursor() as cur:
            cur.execute(
                "select id, warning_id, first_seen, last_seen, opened_at from alert "
                "where closed_at is null"
            )
            open_rows = {r[1]: r for r in cur.fetchall()}
            for wid, text in standing.items():
                row = open_rows.get(wid)
                if row is None:
                    cur.execute(
                        "insert into alert (warning_id, text, first_seen, last_seen) "
                        "values (%s, %s, %s, %s)",
                        (wid, text, now, now),
                    )
                else:
                    opened = row[4] or (now if now - row[2] >= HOLD else None)
                    cur.execute(
                        "update alert set text = %s, last_seen = %s, opened_at = %s where id = %s",
                        (text, now, opened, row[0]),
                    )
            for wid, row in open_rows.items():
                if wid in standing or now - row[3] < HOLD:
                    continue
                if row[4] is None:  # it went away within the hold: never an alert
                    cur.execute("delete from alert where id = %s", (row[0],))
                else:
                    cur.execute(
                        "update alert set closed_at = %s, tries = 0, "
                        "error = case when opened_sent is null then error end where id = %s",
                        (now, row[0]),
                    )
            if now.minute == 11:
                cur.execute(
                    "delete from alert where closed_at < %s", (now - dt.timedelta(days=KEEP_DAYS),)
                )
            # what is due: a start nobody was told, an end whose start was told
            cur.execute(
                "select id, warning_id, text, first_seen, closed_at is not null from alert "
                "where tries < %s and opened_at is not null and ("
                "  (closed_at is null and opened_sent is null) or "
                "  (closed_at is not null and opened_sent is not null and closed_sent is null)"
                ") order by first_seen",
                (MAX_TRIES,),
            )
            due = cur.fetchall()
        conn.commit()
        if not due or not cfg.any:
            return result
        notices = [
            Notice("ended" if ended else "started", wid, text, since)
            for _, wid, text, since, ended in due
        ]
        failed = _send(cfg, notices, senders)
        with conn.cursor() as cur:
            for row_id, _wid, _text, _since, ended in due:
                if failed:
                    cur.execute(
                        "update alert set tries = tries + 1, error = %s where id = %s",
                        ("; ".join(failed)[:500], row_id),
                    )
                else:
                    column = "closed_sent" if ended else "opened_sent"
                    cur.execute(
                        f"update alert set {column} = %s, tries = 0, error = null "  # noqa: S608
                        "where id = %s",
                        (now, row_id),
                    )
        conn.commit()
        if failed:
            result.problems = failed
        else:
            result.sent = len(notices)
        return result
    finally:
        conn.rollback()
        with conn.cursor() as cur:
            cur.execute("select pg_advisory_unlock(%s)", (_LOCK,))
        conn.commit()


# --- a test, and what the page shows --------------------------------------------------------------


@dataclass
class Tested(Result):
    action: str = "test_alerts"
    sent_to: list[str] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems and bool(self.sent_to)


def test(cfg: Config | None = None, senders: dict[str, Sender] | None = None) -> Tested:
    """Send one test notice to every place that is set, and say what happened."""
    cfg = config() if cfg is None else cfg
    senders = SENDERS if senders is None else senders
    result = Tested(problems=cfg.problems())
    if result.problems:
        return result
    if not cfg.any:
        result.problems.append("nowhere to send to: say who gets the alerts and how they are sent")
        return result
    notice = Notice(
        "test",
        "test",
        "This is a test from Plenum. Alerts will arrive here.",
        dt.datetime.now(dt.UTC).replace(microsecond=0),
    )
    for name, on in (("webhook", bool(cfg.webhook_url)), ("email", cfg.email)):
        if not on:
            continue
        failed = _send(
            Config(
                **{
                    **cfg.__dict__,
                    "webhook_url": cfg.webhook_url if name == "webhook" else "",
                    "email_to": cfg.email_to if name == "email" else [],
                }
            ),
            [notice],
            senders,
        )
        if failed:
            result.problems += failed
        else:
            result.sent_to.append(name)
    return result


@dataclass
class AlertRow:
    warning_id: str
    text: str
    first_seen: dt.datetime
    closed_at: dt.datetime | None
    state: str  # "held" | "standing" | "ended"
    told: str  # what was sent, in words
    error: str | None = None


@dataclass
class Alerts(Result):
    action: str = "alerts"
    webhook: str | None = None  # the webhook's host, never its address
    email_to: list[str] = field(default_factory=list)
    way: str = ""  # how alerts are sent: "mail-server", "microsoft365", "webhook" or ""
    email_by: str | None = None  # the way email is sent, in words; None: email is not set up
    mail_server: str | None = None
    hold_minutes: int = int(HOLD.total_seconds() // 60)
    problems: list[str] = field(default_factory=list)
    recent: list[AlertRow] = field(default_factory=list)


def _told(opened_at, opened_sent, closed_at, closed_sent, tries, error, anywhere: bool) -> str:
    if opened_at is None:
        return "not yet: held until it has stood for five minutes"
    if opened_sent is None:
        if error and (closed_at or tries >= MAX_TRIES):
            return "not sent: the sends failed"
        if error:
            return "not sent yet: trying again"
        return "not sent: nowhere to send to" if not anywhere or closed_at else "sending"
    if closed_at is None:
        return "start sent"
    if closed_sent is None:
        if error and tries >= MAX_TRIES:
            return "start sent; the end was not: gave up after five tries"
        return "start sent; sending the end"
    return "start and end sent"


def _email_by(cfg: Config) -> str:
    if cfg.email_way == "mail-server":
        return f"the mail server {cfg.smtp_host}"
    return f"{EMAIL_WAYS[cfg.email_way].name}, as {cfg.m365_sender}"


def alerts(conn: psycopg.Connection, cfg: Config | None = None) -> Alerts:
    """Where alerts go (no secrets) and the last ones."""
    cfg = config() if cfg is None else cfg
    out = Alerts(
        webhook=(urlparse(cfg.webhook_url).hostname or "set") if cfg.webhook_url else None,
        email_to=list(cfg.email_to),
        way=cfg.way,
        email_by=_email_by(cfg) if cfg.email else None,
        mail_server=f"{cfg.smtp_host}:{cfg.smtp_port}" if cfg.smtp_host else None,
        problems=cfg.problems(),
    )
    with conn.cursor() as cur:
        cur.execute(
            "select warning_id, text, first_seen, opened_at, opened_sent, closed_at, closed_sent, "
            "tries, error from alert order by (closed_at is null) desc, first_seen desc limit %s",
            (RECENT,),
        )
        for wid, text, first, opened_at, o_sent, closed_at, c_sent, tries, error in cur.fetchall():
            state = "ended" if closed_at else ("standing" if opened_at else "held")
            out.recent.append(
                AlertRow(
                    wid,
                    text,
                    first,
                    closed_at,
                    state,
                    _told(opened_at, o_sent, closed_at, c_sent, tries, error, cfg.any),
                    error,
                )
            )
    conn.rollback()
    return out
