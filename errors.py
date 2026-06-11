"""Typed domain exceptions for HH collector pipeline."""


class HHError(Exception):
    """Base exception for HH collector errors."""


class HHBlockedError(HHError):
    """Raised when HH blocks client traffic."""


class HHCaptchaError(HHError):
    """Raised when captcha page/challenge is detected."""


class HHRateLimitError(HHError):
    """Raised on explicit HH rate limit responses."""


class HHClientError(HHError):
    """Raised on unexpected HH 4xx client responses."""


class HHUnauthorizedError(HHError):
    """Raised on HTTP 401 responses."""


class HHForbiddenError(HHError):
    """Raised on HTTP 403 responses."""


class HHNotFoundError(HHError):
    """Raised on HTTP 404 responses."""


class HHServerError(HHError):
    """Raised on 5xx HH responses."""


class SafetyPolicyError(RuntimeError):
    """Raised when runtime safety policy intentionally stops execution."""


class ParseError(Exception):
    """Raised when HTML/JSON-LD parsing fails irrecoverably."""
