"""Piazza failures whose messages are safe to show to an MCP client."""


class PiazzaClientError(RuntimeError):
    """Base error for safe Piazza transport failures."""


class PiazzaAuthenticationError(PiazzaClientError):
    """Raised when Piazza credentials or session authentication fail."""
