"""What an acquisition node needs from Plenum: stored logins for its drivers
(`client`) and its device configs kept current (`sync`, `plenum-node-sync`)."""

from plenum_node_credentials.client import (
    REF_SCHEME,
    Credential,
    CredentialClient,
    CredentialDenied,
    CredentialError,
    CredentialUnavailable,
    parse_ref,
    token_path,
)

__version__ = "0.32.1"

__all__ = [
    "REF_SCHEME",
    "Credential",
    "CredentialClient",
    "CredentialDenied",
    "CredentialError",
    "CredentialUnavailable",
    "parse_ref",
    "token_path",
]
