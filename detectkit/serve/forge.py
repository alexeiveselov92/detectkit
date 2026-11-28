"""``pr`` mode: config changes become pull requests, opened by a bot.

:class:`GitHubStore` is a :class:`~detectkit.control.proposals.ConfigStore` over
the GitHub REST API alone — no clone, no ``git`` binary, no working copy to keep
in sync — so it is stateless across replicas. It authenticates with a bot
account's token (``DTK_SERVE_GIT_TOKEN``, environment only) and, for every
change:

1. reads the file on the default branch (the source of truth production runs);
2. creates a branch ``dtk/<kind>-<metric>-<id>`` from the default branch's head;
3. commits the change there (a ``Requested-by:`` trailer names the actor);
4. opens a pull request whose body says who asked, through which door, and that
   nothing is live until a person merges.

The repository's own CI and review decide; detectkit never merges. GitHub
Enterprise Server works through ``--git-api-url``.
"""

from __future__ import annotations

import base64
import re
import secrets
from collections.abc import Callable
from pathlib import PurePosixPath
from typing import Any
from urllib.parse import quote

from detectkit.control.actor import Actor
from detectkit.control.errors import ConflictError, ControlError, InvalidRequestError
from detectkit.control.metric_files import text_digest
from detectkit.control.project import ProjectHandle
from detectkit.control.proposals import ConfigChange

BRANCH_PREFIX = "dtk/"
# A readable branch kind for the changes whose ConfigChange.kind is generic.
_BRANCH_KIND = {"suppress": "suppress", "label": "labels", "apply": "autotune"}
_API_VERSION = "2022-11-28"
_TIMEOUT = 20.0


class ForgeError(ControlError):
    """The code host refused or failed a request (auth, permissions, network)."""


def _safe_branch_part(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "-", value).strip("-.")[:60] or "metric"


class GitHubStore:
    """Metric YAML on a GitHub repository; changes land as pull requests."""

    mode = "pr"

    def __init__(
        self,
        *,
        repo: str,
        token: str,
        api_url: str = "https://api.github.com",
        base: str | None = None,
        paths: dict[str, str] | None = None,
        default_path: str = "",
        client: Any = None,
        log: Callable[[str], None] | None = None,
    ) -> None:
        if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo):
            raise InvalidRequestError(f"--git-repo must be OWNER/NAME, not {repo!r}")
        self.repo = repo
        self._api = api_url.rstrip("/")
        self._base = base
        self._paths = dict(paths or {})
        self._default_path = default_path.strip("/")
        self._log = log or (lambda _line: None)
        if client is None:
            import httpx  # noqa: PLC0415 - an SDK dependency of the [serve] extra

            client = httpx.Client(timeout=_TIMEOUT)
        self._client = client
        self._headers = {
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": _API_VERSION,
            "User-Agent": "detectkit-serve",
        }

    # ── plumbing ─────────────────────────────────────────────────────────

    def _url(self, suffix: str) -> str:
        return f"{self._api}/repos/{self.repo}{suffix}"

    def _request(self, method: str, suffix: str, *, ok: tuple[int, ...], **kw: Any) -> Any:
        try:
            resp = self._client.request(method, self._url(suffix), headers=self._headers, **kw)
        except Exception as exc:  # noqa: BLE001 - network errors become a clear tool error
            raise ForgeError(f"GitHub request failed ({method} {suffix}): {exc}") from exc
        if resp.status_code not in ok:
            detail = ""
            try:
                detail = str(resp.json().get("message", ""))
            except Exception:  # noqa: BLE001
                detail = resp.text[:200]
            if resp.status_code in (401, 403):
                hint = " — check DTK_SERVE_GIT_TOKEN and the bot's access to the repository"
            else:
                hint = ""
            raise ForgeError(f"GitHub {method} {suffix} → {resp.status_code}: {detail}{hint}")
        return resp

    def base_branch(self) -> str:
        if self._base is None:
            self._base = str(self._request("GET", "", ok=(200,)).json()["default_branch"])
        return self._base

    def repo_path(self, project: ProjectHandle, path: str) -> str:
        """The repository path of a project-relative *path*."""
        prefix = self._paths.get(project.name, self._default_path).strip("/")
        return str(PurePosixPath(prefix) / path) if prefix else path

    def _get_file(self, repo_path: str, ref: str) -> tuple[str, str] | None:
        resp = self._request(
            "GET", f"/contents/{quote(repo_path)}", ok=(200, 404), params={"ref": ref}
        )
        if resp.status_code == 404:
            return None
        body = resp.json()
        if not isinstance(body, dict) or body.get("type") != "file":
            raise ForgeError(f"{repo_path} on {ref} is not a file")
        text = base64.b64decode(body.get("content") or "").decode("utf-8")
        return text, str(body["sha"])

    # ── ConfigStore ──────────────────────────────────────────────────────

    def read(self, project: ProjectHandle, path: str) -> str | None:
        found = self._get_file(self.repo_path(project, path), self.base_branch())
        return None if found is None else found[0]

    def submit(self, project: ProjectHandle, change: ConfigChange, actor: Actor) -> dict[str, Any]:
        base = self.base_branch()
        repo_path = self.repo_path(project, change.path)
        current = self._get_file(repo_path, base)
        if change.kind in ("create", "add_file"):
            if current is not None:
                raise ConflictError(f"{repo_path} already exists on {base}")
        else:
            if current is None:
                raise ConflictError(f"{repo_path} is no longer on {base}")
            if change.base_digest is not None and text_digest(current[0]) != change.base_digest:
                raise ConflictError(
                    f"{repo_path} changed on {base} while the change was prepared; nothing "
                    "was proposed — read it again and redo the change"
                )

        head_sha = self._request("GET", f"/git/ref/heads/{quote(base)}", ok=(200,)).json()[
            "object"
        ]["sha"]
        kind = _BRANCH_KIND.get(change.summary.split(" ", 1)[0], change.kind)
        branch = f"{BRANCH_PREFIX}{kind}-{_safe_branch_part(change.metric)}-{secrets.token_hex(3)}"
        self._request(
            "POST", "/git/refs", ok=(201,), json={"ref": f"refs/heads/{branch}", "sha": head_sha}
        )
        try:
            message = self._commit_message(project, change, actor)
            if change.kind == "delete":
                assert current is not None
                self._request(
                    "DELETE",
                    f"/contents/{quote(repo_path)}",
                    ok=(200,),
                    json={"message": message, "sha": current[1], "branch": branch},
                )
            else:
                payload: dict[str, Any] = {
                    "message": message,
                    "content": base64.b64encode((change.text or "").encode("utf-8")).decode(),
                    "branch": branch,
                }
                if current is not None:
                    payload["sha"] = current[1]
                self._request("PUT", f"/contents/{quote(repo_path)}", ok=(200, 201), json=payload)
            pr = self._request(
                "POST",
                "/pulls",
                ok=(201,),
                json={
                    "title": f"detectkit: {change.summary}",
                    "head": branch,
                    "base": base,
                    "body": self._pr_body(project, change, actor, repo_path),
                },
            ).json()
        except Exception:
            self._delete_branch(branch)
            raise
        self._log(f"  [serve] proposal {pr.get('html_url')} ({change.summary}) by {actor.display}")
        return {
            "mode": "pr",
            "applied": False,
            "summary": change.summary,
            "pull_request": pr.get("html_url"),
            "number": pr.get("number"),
            "branch": branch,
            "base": base,
            "path": repo_path,
            "note": "nothing is live until a person merges the pull request",
        }

    def list_proposals(self, project: ProjectHandle, metric: str | None) -> list[dict[str, Any]]:
        """Open pull requests detectkit opened (branches ``dtk/…``) against the base."""
        base = self.base_branch()
        pulls = self._request(
            "GET",
            "/pulls",
            ok=(200,),
            params={"state": "open", "base": base, "per_page": 100},
        ).json()
        out = []
        for pr in pulls:
            ref = str((pr.get("head") or {}).get("ref", ""))
            if not ref.startswith(BRANCH_PREFIX):
                continue
            if metric is not None and f"-{_safe_branch_part(metric)}-" not in ref:
                continue
            out.append(
                {
                    "number": pr.get("number"),
                    "title": pr.get("title"),
                    "url": pr.get("html_url"),
                    "branch": ref,
                    "created_at": pr.get("created_at"),
                    "draft": bool(pr.get("draft")),
                }
            )
        return out

    # ── text ─────────────────────────────────────────────────────────────

    @staticmethod
    def _commit_message(project: ProjectHandle, change: ConfigChange, actor: Actor) -> str:
        return (
            f"detectkit: {change.summary}\n\n"
            f"Proposed through dtk serve for project {project.name}.\n\n"
            f"Requested-by: {actor.identity or 'anonymous'} (via {actor.via})\n"
        )

    @staticmethod
    def _pr_body(project: ProjectHandle, change: ConfigChange, actor: Actor, repo_path: str) -> str:
        verb = {"update": "Updates", "create": "Creates", "delete": "Deletes", "add_file": "Adds"}[
            change.kind
        ]
        lines = [
            f"{verb} `{repo_path}` (project `{project.name}`): {change.summary}.",
            "",
            f"- **Requested by:** {actor.identity or 'anonymous'}, via `{actor.via}` "
            "(detectkit's hosted platform, `dtk serve`)",
        ]
        if change.kind == "add_file":
            lines.append(
                "- **Validated** before this PR was opened against the incident-labels schema "
                "(`dtk autotune` reads the newest labels file)."
            )
        elif change.kind != "delete":
            lines.append(
                "- **Validated** before this PR was opened: the full metric config and every "
                "detector's parameters."
            )
        else:
            lines.append(
                "- The metric's rows in the `_dtk_*` tables stay until `dtk clean` prunes them."
            )
        lines += [
            "",
            "Nothing is live until this pull request is merged. Review it like any other config "
            "change; the repository's own CI decides.",
            "",
            "_Opened by a bot on the requester's behalf._",
        ]
        return "\n".join(lines)

    def _delete_branch(self, branch: str) -> None:
        try:
            self._request("DELETE", f"/git/refs/heads/{quote(branch)}", ok=(204, 404, 422))
        except Exception:  # noqa: BLE001 - cleanup after a failed proposal must not mask it
            self._log(f"  [serve] could not delete the abandoned branch {branch}")
