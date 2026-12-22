"""Settings the operator changes from the app, not the shell.

Two layers, environment wins:

1. The process environment (`plenum.env` on the host) — set by whoever
   installed Plenum. The app shows these as "set by the server" and does not
   change them.
2. A secrets file the app owns, mode 0600, written by the Settings screen:
   `PLENUM_SECRETS_FILE`, else `~/.plenum/secrets.env`. Read on every
   `effective_env()` call, so a save takes effect without a restart.

Keys never leave the host once written: the API reports presence and
length, never the value. Nothing here goes in the database, so a dump of
the model carries no credentials.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

SECRETS_FILE_VAR = "PLENUM_SECRETS_FILE"

# What the Settings screen may set, in display order. `secret` fields are
# never echoed back.
AGENT_FIELDS: tuple[tuple[str, bool], ...] = (
    ("PLENUM_LLM_PROVIDER", False),
    ("PLENUM_LLM_MODEL", False),
    ("PLENUM_LLM_BASE_URL", False),
    # the key for a provider reached over the chat-completions API (0.38.0)
    ("PLENUM_LLM_API_KEY", True),
    ("PLENUM_LLM_MAX_TOOLS", False),
    ("ANTHROPIC_API_KEY", True),
    ("AWS_ACCESS_KEY_ID", True),
    ("AWS_SECRET_ACCESS_KEY", True),
    ("AWS_SESSION_TOKEN", True),
    ("AWS_REGION", False),
)

# Where a Diagnostics warning is sent (0.25.0, docs/alerts.md). The webhook's
# address is kept as a secret: with most chat tools the address is the key.
ALERT_FIELDS: tuple[tuple[str, bool], ...] = (
    ("PLENUM_ALERT_WEBHOOK_URL", True),
    ("PLENUM_ALERT_EMAIL_TO", False),
    ("PLENUM_ALERT_SEND_BY", False),
    ("PLENUM_SMTP_HOST", False),
    ("PLENUM_SMTP_PORT", False),
    ("PLENUM_SMTP_SECURITY", False),
    ("PLENUM_SMTP_USER", False),
    ("PLENUM_SMTP_PASSWORD", True),
    ("PLENUM_SMTP_FROM", False),
    ("PLENUM_M365_TENANT", False),
    ("PLENUM_M365_CLIENT_ID", False),
    ("PLENUM_M365_CLIENT_SECRET", True),
    ("PLENUM_M365_SENDER", False),
    ("PLENUM_PUBLIC_URL", False),
)
_ALLOWED = {k for k, _ in AGENT_FIELDS + ALERT_FIELDS}
_KEY_RE = re.compile(r"^[A-Z][A-Z0-9_]*$")


def secrets_file() -> Path:
    return Path(os.environ.get(SECRETS_FILE_VAR) or Path.home() / ".plenum" / "secrets.env")


def read_secrets(path: Path | None = None) -> dict[str, str]:
    p = path or secrets_file()
    out: dict[str, str] = {}
    if not p.is_file():
        return out
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        if _KEY_RE.match(k):
            out[k] = v
    return out


def write_secrets(values: dict[str, str], path: Path | None = None) -> None:
    """Replace the file's contents with `values` (mode 0600)."""
    p = path or secrets_file()
    p.parent.mkdir(parents=True, exist_ok=True)
    body = "".join(f"{k}={v}\n" for k, v in values.items() if v != "")
    tmp = p.with_suffix(p.suffix + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(body)
    os.replace(tmp, p)
    os.chmod(p, 0o600)


def effective_env(path: Path | None = None) -> dict[str, str]:
    """Secrets file values overlaid by the process environment."""
    env = read_secrets(path)
    env.update({k: v for k, v in os.environ.items() if k in _ALLOWED})
    return env


def describe(
    path: Path | None = None, fields: tuple[tuple[str, bool], ...] = AGENT_FIELDS
) -> list[dict]:
    """One entry per field: where it is set and, for non-secrets, the value."""
    file_vals = read_secrets(path)
    out = []
    for key, secret in fields:
        if key in os.environ:
            src, val = "server", os.environ[key]
        elif key in file_vals:
            src, val = "app", file_vals[key]
        else:
            src, val = None, ""
        out.append(
            {
                "key": key,
                "secret": secret,
                "source": src,
                "value": None if secret else val,
                "length": len(val) if secret and val else 0,
            }
        )
    return out


def update(
    changes: dict[str, str | None],
    path: Path | None = None,
    fields: tuple[tuple[str, bool], ...] = AGENT_FIELDS,
) -> list[dict]:
    """Apply changes to the app-owned file. A None or empty value removes the
    key; a key set by the server is left alone (and reported)."""
    current = read_secrets(path)
    allowed = {k for k, _ in fields}
    for k, v in changes.items():
        if k not in allowed:
            raise ValueError(f"not a setting: {k}")
        if k in os.environ:
            continue  # the server's value wins; the screen shows it as such
        if v is None or v == "":
            current.pop(k, None)
        else:
            current[k] = str(v).strip()
    write_secrets(current, path)
    return describe(path, fields)
