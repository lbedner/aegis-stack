"""A webhook as its sender signs it, for the tests of ``app.core.webhooks``."""

import hashlib
import hmac

SECRET = "shared-with-the-sender"


def signature(body: bytes, secret: str = SECRET) -> str:
    """GitHub's ``X-Hub-Signature-256``."""
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
