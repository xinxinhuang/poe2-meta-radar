"""Server-side verification for Cloudflare Turnstile login and registration tokens."""

from __future__ import annotations

from dataclasses import dataclass

import httpx

SITEVERIFY_URL = "https://challenges.cloudflare.com/turnstile/v0/siteverify"
TOKEN_MAX = 2048


@dataclass(frozen=True)
class TurnstileResult:
    ok: bool
    unavailable: bool = False
    reason: str = ""


async def verify(token: str, remoteip: str, secret: str, expected_action: str, expected_hostname: str,
                 transport: httpx.AsyncBaseTransport | None = None) -> TurnstileResult:
    """Validate a Turnstile token with Cloudflare and require the expected action and hostname."""
    token = (token or "").strip()
    if not token_usable(token):
        return TurnstileResult(False, reason="missing-or-oversized-token")
    if not secret:
        return TurnstileResult(False, unavailable=True, reason="not-configured")
    payload = {"secret": secret, "response": token}
    if remoteip:
        payload["remoteip"] = remoteip
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(5.0), transport=transport) as client:
            response = await client.post(SITEVERIFY_URL, data=payload)
        if response.status_code != 200:
            return TurnstileResult(False, unavailable=True, reason=f"siteverify-http-{response.status_code}")
        answer = response.json()
    except (httpx.HTTPError, ValueError):
        return TurnstileResult(False, unavailable=True, reason="siteverify-unavailable")
    if not isinstance(answer, dict) or answer.get("success") is not True:
        return TurnstileResult(False, reason="challenge-rejected")
    action = str(answer.get("action") or "")
    hostname = str(answer.get("hostname") or "").casefold()
    if action != expected_action:
        return TurnstileResult(False, reason="action-mismatch")
    if not expected_hostname or hostname != expected_hostname.casefold():
        return TurnstileResult(False, reason="hostname-mismatch")
    return TurnstileResult(True)


def token_usable(token: str) -> bool:
    return bool(token) and len(token) <= TOKEN_MAX
