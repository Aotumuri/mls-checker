"""Shared Crowdin API client utilities."""

from __future__ import annotations

import io
import json
import os
import sys
import time
import typing as t
import zipfile

import httpx

API_DEFAULT_BASE = "https://api.crowdin.com/api/v2"


class CrowdinAPIError(RuntimeError):
    """HTTP error raised when the Crowdin API returns a non-success status."""

    def __init__(self, method: str, path: str, status_code: int, detail: str) -> None:
        self.method = method
        self.path = path
        self.status_code = status_code
        self.detail = detail
        message = (
            f"Crowdin API request failed [{method} {path}] "
            f"({status_code}): {detail}"
        )
        super().__init__(message)


def resolve_base_url() -> str:
    """Resolve the Crowdin API base URL from env variables."""
    base_url = os.getenv("CROWDIN_BASE_URL")
    if base_url:
        return base_url.rstrip("/")

    org_domain = os.getenv("CROWDIN_ORGANIZATION_DOMAIN")
    if org_domain:
        return f"https://{org_domain}.api.crowdin.com/api/v2"

    return API_DEFAULT_BASE


class CrowdinClient:
    """Very small Crowdin API v2 client with pagination and report helpers."""

    def __init__(self, token: str, base_url: str, *, verbose: bool = True) -> None:
        self.token = token
        self.base_url = base_url.rstrip("/")
        self.verbose = verbose
        self._client = httpx.Client(
            base_url=f"{self.base_url}/",
            headers={
                "Authorization": f"Bearer {self.token}",
                "Content-Type": "application/json",
                "User-Agent": "crowdin-report-script/1.0",
            },
            timeout=httpx.Timeout(30.0),
        )

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> CrowdinClient:
        return self

    def __exit__(self, exc_type, exc, traceback) -> None:  # noqa: ANN001, D401
        self.close()

    def _request(
        self,
        method: str,
        path: str,
        params: t.Optional[t.Dict[str, t.Any]] = None,
        json_body: t.Optional[t.Any] = None,
    ) -> t.Dict[str, t.Any]:
        filtered_params = {k: v for k, v in (params or {}).items() if v is not None}
        if self.verbose:
            query = str(httpx.QueryParams(filtered_params))
            full_path = path.lstrip("/")
            if query:
                full_path = f"{full_path}?{query}"
            print(
                f"Crowdin API call [{method}]: {self.base_url}/{full_path}",
                file=sys.stderr,
            )

        try:
            response = self._client.request(
                method=method,
                url=path.lstrip("/"),
                params=filtered_params,
                json=json_body,
            )
            response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            detail = exc.response.text
            raise CrowdinAPIError(
                method=method,
                path=path,
                status_code=exc.response.status_code,
                detail=detail,
            ) from exc
        except httpx.HTTPError as exc:
            raise RuntimeError(f"Failed to reach Crowdin API: {exc}") from exc

        if response.status_code == 204 or not response.content:
            return {}
        try:
            return response.json()
        except json.JSONDecodeError as exc:  # pragma: no cover - defensive
            raise RuntimeError(
                f"Expected JSON response from Crowdin API ({method} {path})."
            ) from exc

    def get_json(
        self,
        path: str,
        params: t.Optional[t.Dict[str, t.Any]] = None,
    ) -> t.Dict[str, t.Any]:
        """Perform a single GET request and return its JSON payload."""
        return self._request("GET", path, params)

    def get_project(self, project_id: t.Union[str, int]) -> t.Dict[str, t.Any]:
        response = self._request("GET", f"projects/{project_id}")
        return response.get("data", response)

    def fetch_all(
        self,
        path: str,
        params: t.Optional[t.Dict[str, t.Any]] = None,
        limit: int = 500,
    ) -> t.List[t.Dict[str, t.Any]]:
        items: t.List[t.Dict[str, t.Any]] = []
        offset = 0

        while True:
            page_params = dict(params or {})
            page_params.update({"offset": offset, "limit": limit})
            response = self._request("GET", path, page_params)

            data_items = response.get("data", [])
            # Responses usually wrap each item in {"data": {...}}
            for entry in data_items:
                if isinstance(entry, dict) and "data" in entry:
                    items.append(entry["data"])
                else:
                    items.append(entry)

            # Break if we've exhausted the dataset.
            pagination = response.get("pagination")
            if pagination:
                total = pagination.get("totalCount")
                if total is not None and offset + limit >= total:
                    break

            if len(data_items) < limit:
                break

            offset += limit

        return items

    def create_report(
        self, project_id: t.Union[str, int], name: str, schema: t.Dict[str, t.Any]
    ) -> str:
        response = self._request(
            "POST",
            f"projects/{project_id}/reports",
            json_body={"name": name, "schema": schema},
        )
        data = response.get("data", response)
        report_id = data.get("id")
        if not report_id:
            raise RuntimeError("Crowdin API did not return a report ID.")
        return str(report_id)

    def get_report(
        self, project_id: t.Union[str, int], report_id: t.Union[str, int]
    ) -> t.Dict[str, t.Any]:
        response = self._request("GET", f"projects/{project_id}/reports/{report_id}")
        return response.get("data", response)

    def delete_report(
        self, project_id: t.Union[str, int], report_id: t.Union[str, int]
    ) -> None:
        self._request("DELETE", f"projects/{project_id}/reports/{report_id}")

    def wait_for_report(
        self,
        project_id: t.Union[str, int],
        report_id: t.Union[str, int],
        *,
        poll_interval: float = 2.0,
        timeout: float = 120.0,
    ) -> t.Dict[str, t.Any]:
        """Poll a report until it is finished or failed."""
        start = time.monotonic()
        while True:
            data = self.get_report(project_id, report_id)
            status = (data.get("status") or "").lower()
            if status == "finished":
                return data
            if status == "failed":
                raise RuntimeError(f"Crowdin report {report_id} failed to finish.")
            if time.monotonic() - start > timeout:
                raise RuntimeError(
                    f"Timed out while waiting for Crowdin report {report_id}."
                )
            time.sleep(poll_interval)

    def download_report_json(self, download_url: str) -> t.Any:
        """Download a report payload and decode it as JSON."""
        if self.verbose:
            print(f"Crowdin report download: {download_url}", file=sys.stderr)
        try:
            response = self._client.get(download_url)
            response.raise_for_status()
        except httpx.HTTPError as exc:
            raise RuntimeError(f"Failed to download Crowdin report: {exc}") from exc

        content = response.content
        if content.startswith(b"PK"):
            with zipfile.ZipFile(io.BytesIO(content)) as archive:
                names = archive.namelist()
                if not names:
                    raise RuntimeError("Downloaded report archive is empty.")
                first_name = names[0]
                with archive.open(first_name) as file_obj:
                    content = file_obj.read()

        try:
            return json.loads(content.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise RuntimeError("Crowdin report is not valid JSON.") from exc

    def generate_report(
        self,
        project_id: t.Union[str, int],
        name: str,
        schema: t.Dict[str, t.Any],
        *,
        poll_interval: float = 2.0,
        timeout: float = 120.0,
        delete: bool = True,
    ) -> t.Any:
        """Generate a report and return the parsed JSON payload."""
        report_id = self.create_report(project_id, name, schema)
        try:
            result = self.wait_for_report(
                project_id, report_id, poll_interval=poll_interval, timeout=timeout
            )
            download_url = result.get("downloadUrl")
            if not download_url:
                raise RuntimeError("Crowdin report did not provide a download URL.")
            return self.download_report_json(download_url)
        finally:
            if delete:
                try:
                    self.delete_report(project_id, report_id)
                except CrowdinAPIError:
                    pass
