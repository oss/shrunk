"""Webhook authentication must accept signed bytes and reject modified requests."""

import pytest

from shrunk.util.verification import verify_signature


BODY = b'{"event":"push"}'
SECRET = "test-webhook-secret"
SIGNATURE = "sha256=98a4f4d3ad51c916cc8da83717a84ca3193781b04c061215ca30bbedfd38cd56"


def test_valid_webhook_signature() -> None:
    verify_signature(BODY, SECRET, SIGNATURE)


def test_webhook_requires_a_configured_secret() -> None:
    with pytest.raises(ValueError, match="webhook secret is not configured"):
        verify_signature(BODY, "", SIGNATURE)


@pytest.mark.parametrize(
    ("body", "secret", "signature"),
    [
        (BODY + b" ", SECRET, SIGNATURE),
        (BODY, "different-secret", SIGNATURE),
        (BODY, SECRET, "sha256=" + "0" * 64),
        (BODY, SECRET, SIGNATURE.removeprefix("sha256=")),
        (BODY, SECRET, SIGNATURE.replace("sha256=", "sha1=")),
        (BODY, SECRET, ""),
        (BODY, SECRET, None),
    ],
)
def test_invalid_webhook_signature(body: bytes, secret: str, signature: str | None) -> None:
    with pytest.raises(ValueError, match="signature"):
        verify_signature(body, secret, signature)


@pytest.mark.parametrize("secret", [None, ""])
def test_missing_webhook_secret(secret: str | None) -> None:
    with pytest.raises(ValueError, match="secret"):
        verify_signature(BODY, secret, SIGNATURE)


def test_non_ascii_signature_is_rejected_not_crashed() -> None:
    with pytest.raises(ValueError, match="signature"):
        verify_signature(BODY, SECRET, "sha256=\u00e9" + "0" * 62)
