"""Typed start-up errors for ``dtk serve`` (mapped to a friendly CLI exit)."""

from __future__ import annotations


class ServeError(Exception):
    """``dtk serve`` can't start: bad settings, a project that won't open, …"""


class ServeDependencyMissing(ServeError):
    """The optional ``[serve]`` extra (the MCP SDK + its ASGI server) is not installed."""
