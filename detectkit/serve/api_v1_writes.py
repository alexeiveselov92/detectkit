"""``/api/v1`` writes (RFC 0001 phase 4c·1): the MCP write tools as ``POST`` routes.

Only with ``--enable-writes``. Each route calls the very function its MCP write tool
calls (:mod:`detectkit.serve.write_tools`), with the actor taken from the identity
header (``via="api"``). Roles, two-step confirmation tokens and the audit row are
therefore the same as over MCP. Two reads that need the platform ride along as
``GET``: the config store's view of a metric (``…/config-source``, the
``base_digest`` a change proposal needs) and the audit log (``…/audit``, operator).

``…/jobs/{id}/stop`` stops a job (its starter as an editor, anyone else as an
operator). ``…/drafts/parse``, ``…/drafts/osi-inspect`` and ``…/drafts/osi-import`` are
the metric editor's helpers: they change nothing, so they need the editor role and
write no audit row (RFC 0001 4c·2b).

A browser reaches this API through a proxy that adds the bearer to every request,
so a cross-site page could otherwise post through the user's session. Every ``POST``
therefore needs ``Content-Type: application/json`` (a plain HTML form can't send it
without a CORS preflight), and a request whose ``Origin`` names another host than
the one it was sent to is refused.

Bodies are JSON objects. They are strict: an unknown key, a missing required key or
a value of the wrong type is a ``400`` naming what the route accepts.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

from detectkit.control import drafts
from detectkit.control.actor import Actor
from detectkit.control.errors import ForbiddenError, InvalidRequestError
from detectkit.control.roles import Role
from detectkit.serve import tune_web as tw
from detectkit.serve import write_tools as w

if TYPE_CHECKING:
    from detectkit.serve.platform import Platform

MAX_BODY_BYTES = 1_000_000
_AUDIT_DEFAULT = 50
_AUDIT_CAP = 500

# A body field: (name, kind, default). Kinds: "str" (required), "str?" (optional),
# "list?" (an optional list of strings). A required field's default is unused.
_Field = tuple[str, str, Any]


@dataclass(frozen=True)
class WriteRoute:
    """One ``POST`` endpoint: its path pattern, its body fields and the tool it runs.

    ``run(platform, actor, project, path_args, body)`` returns a JSON-able dict.
    """

    pattern: tuple[str, ...]
    fields: tuple[_Field, ...]
    run: Callable[..., dict[str, Any]]
    raw: bool = False  # the body goes to the tool as-is; the tool validates it


def build_write_routes() -> list[WriteRoute]:
    proj = ("projects", "{project}")
    metric = (*proj, "metrics", "{metric}")
    return [
        WriteRoute(
            (*proj, "jobs", "run"),
            (
                ("select", "str", None),
                ("steps", "list?", None),
                ("from", "str?", None),
                ("to", "str?", None),
            ),
            lambda pf, a, p, _x, b: w.run_pipeline(
                pf,
                a,
                project=p,
                select=b["select"],
                steps=b["steps"],
                from_ts=b["from"],
                to_ts=b["to"],
            ),
        ),
        WriteRoute(
            (*proj, "jobs", "autotune"),
            (
                ("metric", "str", None),
                ("from", "str?", None),
                ("to", "str?", None),
                ("labels_yaml", "str?", None),
                ("scoring", "str?", None),
            ),
            lambda pf, a, p, _x, b: w.run_autotune(
                pf,
                a,
                project=p,
                metric=b["metric"],
                from_ts=b["from"],
                to_ts=b["to"],
                labels_yaml=b["labels_yaml"],
                scoring=b["scoring"],
            ),
        ),
        WriteRoute(
            (*proj, "jobs", "{job}", "proposal"),
            (),
            lambda pf, a, p, x, _b: w.propose_autotune_result(pf, a, project=p, job_id=x["job"]),
        ),
        # The tune cockpit's two buttons (RFC 0001 4d): its own bodies, as dtk tune posts them.
        WriteRoute(
            (*proj, "metrics", "{metric}", "tune", "apply"),
            (),
            lambda pf, a, p, x, b: w.propose_tuned_config(
                pf, a, project=p, metric=x["metric"], apply=b
            ),
            raw=True,
        ),
        WriteRoute(
            (*proj, "metrics", "{metric}", "tune", "autotune"),
            (),
            lambda pf, a, p, x, b: tw.start_autotune(pf, a, p, x["metric"], b),
            raw=True,
        ),
        WriteRoute(
            (*proj, "metrics", "{metric}", "tune", "labels"),
            (("yaml", "str", None), ("name", "str?", "")),
            lambda pf, a, p, x, b: w.save_incident_labels(
                pf, a, project=p, metric=x["metric"], labels_yaml=b["yaml"], name=b["name"]
            ),
        ),
        WriteRoute(
            (*proj, "jobs", "{job}", "stop"),
            (),
            lambda pf, a, p, x, _b: w.stop_job(pf, a, project=p, job_id=x["job"]),
        ),
        # The editor's helpers (RFC 0001 4c·2b): change nothing, editor role, no audit.
        WriteRoute(
            (*proj, "drafts", "parse"),
            (("text", "str", None),),
            lambda pf, a, p, _x, b: w.draft(
                pf, a, project=p, run=lambda: drafts.parse_metric_draft(b["text"])
            ),
        ),
        WriteRoute(
            (*proj, "drafts", "osi-inspect"),
            (("text", "str", None),),
            lambda pf, a, p, _x, b: w.draft(
                pf, a, project=p, run=lambda: drafts.osi_inspect(b["text"])
            ),
        ),
        WriteRoute(
            (*proj, "drafts", "osi-import"),
            (),
            lambda pf, a, p, _x, b: w.draft(pf, a, project=p, run=lambda: drafts.osi_import(b)),
            raw=True,
        ),
        WriteRoute(
            (*proj, "unlock", "preview"),
            (("select", "str", None),),
            lambda pf, a, p, _x, b: w.preview_unlock(pf, a, project=p, select=b["select"]),
        ),
        WriteRoute(
            (*proj, "unlock"),
            (("select", "str", None), ("confirmation", "str", None)),
            lambda pf, a, p, _x, b: w.unlock(
                pf, a, project=p, select=b["select"], confirmation=b["confirmation"]
            ),
        ),
        WriteRoute(
            (*proj, "proposals"),
            (("yaml", "str", None), ("folder", "str?", "")),
            lambda pf, a, p, _x, b: w.propose_metric_create(
                pf, a, project=p, yaml=b["yaml"], folder=b["folder"] or ""
            ),
        ),
        WriteRoute(
            (*metric, "proposals"),
            (("yaml", "str", None), ("base_digest", "str", None)),
            lambda pf, a, p, x, b: w.propose_metric_change(
                pf,
                a,
                project=p,
                metric=x["metric"],
                yaml=b["yaml"],
                base_digest=b["base_digest"],
            ),
        ),
        WriteRoute(
            (*metric, "clean", "preview"),
            (),
            lambda pf, a, p, x, _b: w.preview_clean(pf, a, project=p, metric=x["metric"]),
        ),
        WriteRoute(
            (*metric, "clean"),
            (("confirmation", "str", None),),
            lambda pf, a, p, x, b: w.clean(
                pf, a, project=p, metric=x["metric"], confirmation=b["confirmation"]
            ),
        ),
        WriteRoute(
            (*metric, "delete", "preview"),
            (),
            lambda pf, a, p, x, _b: w.preview_delete_metric(pf, a, project=p, metric=x["metric"]),
        ),
        WriteRoute(
            (*metric, "delete"),
            (("confirmation", "str", None),),
            lambda pf, a, p, x, b: w.propose_metric_delete(
                pf, a, project=p, metric=x["metric"], confirmation=b["confirmation"]
            ),
        ),
        WriteRoute(
            (*metric, "suppress", "preview"),
            (("until", "str", None),),
            lambda pf, a, p, x, b: w.preview_suppress_alerts(
                pf, a, project=p, metric=x["metric"], until=b["until"]
            ),
        ),
        WriteRoute(
            (*metric, "suppress"),
            (("until", "str", None), ("confirmation", "str", None)),
            lambda pf, a, p, x, b: w.suppress_alerts(
                pf,
                a,
                project=p,
                metric=x["metric"],
                until=b["until"],
                confirmation=b["confirmation"],
            ),
        ),
        WriteRoute(
            (*metric, "labels"),
            (("labels_yaml", "str", None), ("name", "str?", "")),
            lambda pf, a, p, x, b: w.save_incident_labels(
                pf,
                a,
                project=p,
                metric=x["metric"],
                labels_yaml=b["labels_yaml"],
                name=b["name"] or "",
            ),
        ),
    ]


def match_write(
    routes: list[WriteRoute], segments: list[str]
) -> tuple[WriteRoute, dict[str, str]] | None:
    for route in routes:
        if len(route.pattern) != len(segments):
            continue
        args: dict[str, str] = {}
        for want, got in zip(route.pattern, segments, strict=True):
            if want.startswith("{"):
                if not got:
                    break
                args[want[1:-1]] = got
            elif want != got:
                break
        else:
            return route, args
    return None


def check_request(headers: dict[bytes, bytes]) -> None:
    """The CSRF guard: a JSON body, and no foreign ``Origin``."""
    ctype = headers.get(b"content-type", b"").decode("latin-1").split(";")[0].strip().lower()
    if ctype != "application/json":
        raise InvalidRequestError("a POST to /api/v1 needs Content-Type: application/json")
    origin = headers.get(b"origin")
    if origin:
        sent_to = headers.get(b"x-forwarded-host") or headers.get(b"host") or b""
        origin_host = urlsplit(origin.decode("latin-1")).netloc.lower()
        if origin_host != sent_to.decode("latin-1").split(",")[0].strip().lower():
            raise ForbiddenError(
                f"cross-origin POST refused (Origin {origin_host!r} is not this host)"
            )


def parse_body(route: WriteRoute, raw: bytes) -> dict[str, Any]:
    if len(raw) > MAX_BODY_BYTES:
        raise InvalidRequestError(f"the body is over {MAX_BODY_BYTES} bytes")
    try:
        data = json.loads(raw.decode("utf-8")) if raw.strip() else {}
    except (UnicodeDecodeError, ValueError) as exc:
        raise InvalidRequestError(f"the body is not valid JSON: {exc}") from None
    if not isinstance(data, dict):
        raise InvalidRequestError("the body must be a JSON object")
    if route.raw:
        return data
    allowed = {name for name, _k, _d in route.fields}
    unknown = sorted(set(data) - allowed)
    if unknown:
        accepted = ", ".join(sorted(allowed)) or "none"
        raise InvalidRequestError(f"unknown field {unknown[0]!r} (this route accepts: {accepted})")
    out: dict[str, Any] = {}
    for name, kind, default in route.fields:
        value = data.get(name)
        if value is None:
            if kind == "str":
                raise InvalidRequestError(f"{name!r} is required")
            out[name] = default
        elif kind in ("str", "str?"):
            if not isinstance(value, str):
                raise InvalidRequestError(f"{name!r} must be a string")
            out[name] = value
        else:  # "list?"
            if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
                raise InvalidRequestError(f"{name!r} must be a list of strings")
            out[name] = value
    return out


# ── the two reads that need the platform ────────────────────────────────────


def config_source(platform: Platform, project: str, metric: str) -> dict[str, Any]:
    """The metric's text as the config store holds it, plus the ``base_digest``."""
    return w.get_metric_source(platform, project=project, metric=metric)


def list_proposals(platform: Platform, project: str, metric: str | None) -> dict[str, Any]:
    return w.list_proposals(platform, project=project, metric=metric)


def list_audit(platform: Platform, actor: Actor, project: str, limit: int) -> dict[str, Any]:
    """The newest audit rows of one project. Operator and up: it shows who did what."""
    from detectkit.serve.platform import _iso  # noqa: PLC0415

    platform.roles.require(actor, Role.operator, "reading the audit log")
    rt = platform.runtime(project)
    capped = max(1, min(int(limit or _AUDIT_DEFAULT), _AUDIT_CAP))
    internal = rt.handle.require_internal()
    with rt.handle.lock:
        rows = internal.list_audit_records(capped)
    records = []
    for row in rows:
        params = row.get("params_json")
        try:
            parsed = json.loads(params) if isinstance(params, str) else params
        except ValueError:
            parsed = params
        records.append(
            {
                "audit_id": row.get("audit_id"),
                "at": _iso(row.get("created_at")),
                "actor": row.get("actor"),
                "via": row.get("via"),
                "action": row.get("action"),
                "target": row.get("target"),
                "params": parsed,
                "result": row.get("result"),
                "detail": row.get("detail"),
                "job_id": row.get("job_id"),
            }
        )
    return {"project": rt.handle.name, "count": len(records), "records": records}
