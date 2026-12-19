"""The app's own exception type and the mapping from library errors to safe replies.

Replies never carry tokens, codes the user typed, raw GAC responses or stack
traces: only a fixed message per failure class, plus a bounded GAC result code
where the library exposes one.
"""
from __future__ import annotations

import logging

from ._vendor.gac_connect.errors import (
    AccountSessionEnded,
    AuthExpiredError,
    CaptchaError,
    CommandError,
    GacError,
    LoginError,
    PinRequiredError,
    RateLimitedError,
    RegionError,
    ResponseError,
)
from .logging_setup import redact

_LOGGER = logging.getLogger(__name__)


class AppError(Exception):
    def __init__(self, status: int, code: str, message: str, *, retry_after: int | None = None,
                 extra: dict | None = None) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.retry_after = retry_after
        self.extra = extra or {}

    def body(self) -> dict:
        out = {"error": {"code": self.code, "message": self.message}}
        if self.retry_after is not None:
            out["error"]["retry_after"] = self.retry_after
        out["error"].update(self.extra)
        return out


# Messages from local phone validation are fixed strings in phone.py and safe to show.
_SAFE_LOGIN_MESSAGES = {
    "Enter a local phone number or an explicit international number",
    "The phone country code does not match the selected region",
    "The phone number is empty",
}


def map_gac_error(err: Exception, *, during: str) -> AppError:
    """Translate a library exception into an AppError (and log it safely)."""
    _LOGGER.warning("GAC %s failed: %s: %s", during, type(err).__name__, redact(str(err))[:200])
    if isinstance(err, RateLimitedError):
        wait = int(err.retry_after or 60)
        return AppError(429, "gac_rate_limited",
                        f"GAC asked us to slow down. Wait about {wait} seconds and try again.", retry_after=wait)
    if isinstance(err, AuthExpiredError):
        return AppError(401, "gac_session_expired",
                        "Your GAC session has ended (possibly because the official app signed in). Sign in again.")
    if isinstance(err, AccountSessionEnded):
        return AppError(409, "gac_account_session_ended",
                        "GAC ended the account session, usually because the official app signed in. Sign in again.")
    if isinstance(err, CaptchaError):
        return AppError(400, "captcha_rejected", "The puzzle position was not accepted. Try the new puzzle.")
    if isinstance(err, LoginError):
        text = str(err)
        if text in _SAFE_LOGIN_MESSAGES:
            return AppError(400, "invalid_phone", text)
        if during == "sms":
            return AppError(400, "sms_refused",
                            "GAC refused to send a code. Check that this number is registered with GAC "
                            "in the Philippines, then try again later.")
        if during == "verify":
            return AppError(400, "code_rejected", "The verification code was not accepted. Check it and try again.")
        return AppError(400, "login_failed", "Sign-in could not be completed. Start again.")
    if isinstance(err, PinRequiredError):
        return AppError(422, "pin_required", "This command needs the remote-control PIN, which is not supported.")
    if isinstance(err, CommandError):
        reason = err.reason or "the vehicle or GAC rejected the command"
        extra = {"gac_code": err.code} if err.code else {}
        return AppError(422, "command_rejected", f"Command rejected: {reason}.", extra=extra)
    if isinstance(err, RegionError):
        return AppError(400, "invalid_region", "That region is not available.")
    if isinstance(err, ResponseError):
        return AppError(502, "gac_unavailable", "GAC did not give a usable answer. Try again shortly.")
    if isinstance(err, GacError):
        return AppError(502, "gac_error", "The request to GAC failed. Try again shortly.")
    if isinstance(err, ValueError):
        return AppError(422, "invalid_parameters", str(err)[:200])
    return AppError(500, "internal_error", "Something went wrong.")
