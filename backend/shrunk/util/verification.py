import hashlib
import hmac
import logging


def verify_signature(
    payload_body: bytes,
    secret_token: str | None,
    signature_header: str | None,
    *,
    logger: logging.Logger | None = None,
) -> None:
    """Verify that the payload was sent from GitHub by validating SHA256.

    Raise and return 403 if not authorized.

    Args:
        payload_body: original request body to verify (request.body())
        secret_token: GitHub app webhook token (WEBHOOK_SECRET)
        signature_header: header received from GitHub (x-hub-signature-256)
    """
    logger = logger or logging.getLogger("shrunk")
    if not isinstance(secret_token, str) or not secret_token:
        raise ValueError("webhook secret is not configured")
    # hmac.compare_digest raises TypeError on non-ASCII str, which would surface as a 500.
    if not isinstance(signature_header, str) or not signature_header or not signature_header.isascii():
        logger.error("x-hub-signature-256 header is missing!")
        raise ValueError("missing signature header")
    hash_object = hmac.new(secret_token.encode("utf-8"), msg=payload_body, digestmod=hashlib.sha256)
    expected_signature = "sha256=" + hash_object.hexdigest()

    if not hmac.compare_digest(expected_signature, signature_header):
        logger.error("Request signatures didn't match!")
        raise ValueError("signature mismatch")
