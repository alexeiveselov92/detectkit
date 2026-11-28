"""Typed errors for the control layer.

Every query and action raises a :class:`ControlError` subclass for an expected
failure (an unknown metric, a malformed argument, a busy pipeline, no data yet),
so each door maps it to its own surface without parsing messages: ``dtk ui`` to
an HTTP status (:attr:`ControlError.http_status`), ``dtk mcp`` to a tool-call
error. Unexpected failures stay ordinary exceptions.
"""

from __future__ import annotations


class ControlError(Exception):
    """Base class for every expected control-layer failure."""

    http_status = 400


class InvalidRequestError(ControlError):
    """An argument is malformed or out of range (a bad window, date, selector, …)."""


class NotFoundError(ControlError):
    """The named metric, job or project doesn't exist (or is outside the scope)."""

    http_status = 404


class ConflictError(ControlError):
    """The request is valid but can't run now: a pipeline job is already running,
    a tuner holds the metric, a digest is stale.

    Kept at HTTP 400 (not 409) so ``dtk ui``'s responses stay byte-identical.
    """


class ForbiddenError(ControlError):
    """The actor is not allowed to do this: no identity, or a role too low for the action."""

    http_status = 403


class NotReadyError(ControlError):
    """The project has no data yet: the state database or the internal tables
    are missing because no ``dtk run`` has executed."""
