"""RFC 9457 Problem Details error hierarchy for the application layer."""

from __future__ import annotations


class ProblemError(Exception):
    """Base application error serialized as application/problem+json."""

    def __init__(
        self,
        status: int,
        code: str,
        title: str,
        detail: str,
        problem_type: str = "about:blank",
    ) -> None:
        super().__init__(detail)
        self.status = status
        self.code = code
        self.title = title
        self.detail = detail
        self.problem_type = problem_type


class UnauthorizedError(ProblemError):
    """401 Authentication required or invalid credentials."""

    def __init__(
        self, code: str = "UNAUTHORIZED", detail: str = "Authentication required."
    ) -> None:
        super().__init__(401, code, "Unauthorized", detail, "https://aushadhipulse.org/probs/auth")


class ForbiddenError(ProblemError):
    """403 Deny-by-default authorization / BOLA / SoD violation."""

    def __init__(self, code: str = "FORBIDDEN", detail: str = "Action not permitted.") -> None:
        super().__init__(403, code, "Forbidden", detail, "https://aushadhipulse.org/probs/forbidden")


class NotFoundError(ProblemError):
    """404 Resource not found or hidden by RLS scope."""

    def __init__(self, code: str = "NOT_FOUND", detail: str = "Resource not found.") -> None:
        super().__init__(404, code, "Not Found", detail, "https://aushadhipulse.org/probs/not-found")


class ConflictError(ProblemError):
    """409 Optimistic concurrency or idempotency conflict."""

    def __init__(self, code: str = "CONFLICT", detail: str = "State conflict.") -> None:
        super().__init__(409, code, "Conflict", detail, "https://aushadhipulse.org/probs/conflict")


class UnprocessableError(ProblemError):
    """422 Domain validation error."""

    def __init__(
        self, code: str = "VALIDATION_ERROR", detail: str = "Invalid domain input."
    ) -> None:
        super().__init__(
            422, code, "Unprocessable Entity", detail, "https://aushadhipulse.org/probs/validation"
        )


class RateLimitedError(ProblemError):
    """429 Token bucket rate limit or lockout exceeded."""

    def __init__(self, code: str = "RATE_LIMITED", detail: str = "Too many requests.") -> None:
        super().__init__(
            429, code, "Too Many Requests", detail, "https://aushadhipulse.org/probs/rate-limit"
        )
