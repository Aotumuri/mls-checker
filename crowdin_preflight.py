"""Preflight checks for Crowdin environment settings."""

from __future__ import annotations

import os
import typing as t

from crowdin_client import CrowdinClient, resolve_base_url


class PreflightCheckError(RuntimeError):
    """Raised when environment validation fails."""


def run_preflight_checks(
    token: t.Optional[str],
    project_id: t.Optional[str],
) -> t.Dict[str, t.Any]:
    """Validate env vars and ensure the Crowdin project is reachable."""
    missing_fields = []
    if not token:
        missing_fields.append("CROWDIN_API_TOKEN")
    if not project_id:
        missing_fields.append("CROWDIN_PROJECT_ID")

    if missing_fields:
        joined = ", ".join(missing_fields)
        hints = []
        if not os.path.exists(os.path.join(os.getcwd(), ".env")):
            hints.append("create a .env file based on .env.example")
        else:
            hints.append("double-check values in your .env file")
        hint_text = "; ".join(hints)
        raise PreflightCheckError(
            f"Missing required environment variables: {joined}. "
            f"Please {hint_text}."
        )

    base_url = resolve_base_url()
    try:
        with CrowdinClient(token=token, base_url=base_url) as client:
            project = client.get_project(project_id)
    except RuntimeError as exc:
        raise PreflightCheckError(
            f"Failed to access project {project_id}: {exc}"
        ) from exc

    return {
        "token": token,
        "project_id": str(project_id),
        "project": project,
        "base_url": base_url,
    }
