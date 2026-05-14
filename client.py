from __future__ import annotations

import base64
import json
import time
from dataclasses import dataclass
from http.cookiejar import CookieJar
from typing import Any, Protocol
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urljoin
from urllib.request import HTTPCookieProcessor, Request, build_opener

from .config import WorldQuantConfig


class WorldQuantError(RuntimeError):
    """Base client error."""


class AuthenticationError(WorldQuantError):
    """Raised when authentication fails."""


class ApiResponseError(WorldQuantError):
    """Raised when the API returns an unexpected response."""

    def __init__(self, message: str, *, status: int | None = None, body: Any | None = None, headers: dict[str, str] | None = None) -> None:
        super().__init__(message)
        self.status = status
        self.body = body
        self.headers = headers or {}


@dataclass(frozen=True)
class ResponseData:
    status: int
    headers: dict[str, str]
    body: Any


class Transport(Protocol):
    def request(
        self,
        method: str,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        json_body: Any | None = None,
    ) -> ResponseData:
        ...


class UrllibTransport:
    def __init__(self) -> None:
        self._opener = build_opener(HTTPCookieProcessor(CookieJar()))

    def request(
        self,
        method: str,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        json_body: Any | None = None,
    ) -> ResponseData:
        request_headers = dict(headers or {})
        data: bytes | None = None
        if json_body is not None:
            data = json.dumps(json_body).encode("utf-8")
            request_headers.setdefault("Content-Type", "application/json")
        request = Request(url, data=data, headers=request_headers, method=method.upper())
        try:
            response = self._opener.open(request)
        except HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")
            headers_map = {key: value for key, value in exc.headers.items()}
            parsed_body = _decode_body(body)
            return ResponseData(status=exc.code, headers=headers_map, body=parsed_body)
        except URLError as exc:
            raise ApiResponseError(f"Network error calling {url}: {exc}") from exc

        raw = response.read().decode("utf-8", errors="replace")
        headers_map = {key: value for key, value in response.headers.items()}
        return ResponseData(status=response.status, headers=headers_map, body=_decode_body(raw))


def _decode_body(raw: str) -> Any:
    if not raw:
        return None
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return raw


def _basic_auth_header(username: str, password: str) -> str:
    token = base64.b64encode(f"{username}:{password}".encode("utf-8")).decode("ascii")
    return f"Basic {token}"


class WorldQuantClient:
    def __init__(self, config: WorldQuantConfig, transport: Transport | None = None) -> None:
        self.config = config
        self.transport = transport or UrllibTransport()
        self._authenticated = False

    def authenticate(self) -> bool:
        response = self.transport.request(
            "POST",
            self._url("/authentication"),
            headers={"Authorization": _basic_auth_header(self.config.username, self.config.password)},
        )
        if response.status in {200, 201, 204}:
            self._authenticated = True
            return True
        raise AuthenticationError(f"WorldQuant authentication failed with status {response.status}")

    def get_operators(self) -> list[dict[str, Any]]:
        body = self._request_json("GET", "/operators")
        return _extract_results(body)

    def get_data_fields(self, dataset_id: str | None = None, limit: int = 50, offset: int = 0) -> list[dict[str, Any]]:
        params: dict[str, Any] = {
            "instrumentType": self.config.simulation.instrument_type,
            "region": self.config.simulation.region,
            "delay": self.config.simulation.delay,
            "universe": self.config.simulation.universe,
            "limit": limit,
            "offset": offset,
        }
        if dataset_id:
            params["dataset.id"] = dataset_id
        query = f"?{urlencode(params)}"
        body = self._request_json("GET", f"/data-fields{query}")
        return _extract_results(body)

    def verify_expression(self, expression: str) -> dict[str, Any]:
        body = self._request_json("POST", "/alphas/verify", json_body={"expression": expression})
        if not isinstance(body, dict):
            raise ApiResponseError("Expected verify response to be a JSON object")
        return body

    def submit_simulation(self, expression: str) -> str:
        payload = {
            "type": "REGULAR",
            "settings": {
                "instrumentType": self.config.simulation.instrument_type,
                "region": self.config.simulation.region,
                "universe": self.config.simulation.universe,
                "delay": self.config.simulation.delay,
                "decay": self.config.simulation.decay,
                "neutralization": self.config.simulation.neutralization,
                "truncation": self.config.simulation.truncation,
                "pasteurization": self.config.simulation.pasteurization,
                "unitHandling": self.config.simulation.unit_handling,
                "nanHandling": self.config.simulation.nan_handling,
                "language": self.config.simulation.language,
                "visualization": self.config.simulation.visualization,
            },
            "regular": expression,
        }
        response = self._request("POST", "/simulations", json_body=payload)
        if response.status not in {200, 201, 202}:
            raise ApiResponseError(f"Simulation submission failed with status {response.status}")
        location = response.headers.get("Location") or response.headers.get("location")
        if location:
            return location
        if isinstance(response.body, dict):
            simulation_id = response.body.get("id") or response.body.get("simulationId")
            if simulation_id:
                return self._url(f"/simulations/{simulation_id}")
        raise ApiResponseError("Simulation response did not include a polling location")

    def poll_simulation(self, location: str, *, sleep_fn: Any = time.sleep) -> dict[str, Any]:
        deadline = time.monotonic() + self.config.polling_timeout_seconds
        url = location if location.startswith("http") else self._url(location)
        last_body: dict[str, Any] = {}
        while time.monotonic() < deadline:
            response = self.transport.request("GET", url)
            if response.status not in {200, 202}:
                raise ApiResponseError(f"Simulation polling failed with status {response.status}")
            body = response.body if isinstance(response.body, dict) else {}
            last_body = body
            status = str(body.get("status", "")).upper()
            if status in {"COMPLETE", "COMPLETED", "DONE"}:
                return body
            if status in {"FAILED", "ERROR", "CANCELLED"}:
                return body
            retry_after = response.headers.get("Retry-After") or response.headers.get("retry-after")
            try:
                delay = int(retry_after) if retry_after else self.config.polling_interval_seconds
            except ValueError:
                delay = self.config.polling_interval_seconds
            sleep_fn(delay)
        if last_body:
            last_body.setdefault("status", "TIMEOUT")
            return last_body
        return {"status": "TIMEOUT"}

    def get_alpha(self, alpha_id: str) -> dict[str, Any]:
        body = self._request_json("GET", f"/alphas/{alpha_id}")
        if not isinstance(body, dict):
            raise ApiResponseError("Expected alpha response to be a JSON object")
        return body

    def submit_alpha(self, alpha_id: str) -> dict[str, Any]:
        response = self._request("POST", f"/alphas/{alpha_id}/submit")
        if response.status in {200, 201, 202, 204}:
            return _normalize_dict(response.body)
        patch_response = self._request("PATCH", f"/alphas/{alpha_id}", json_body={"status": "SUBMITTED"})
        if patch_response.status in {200, 202}:
            return _normalize_dict(patch_response.body)
        raise ApiResponseError(f"Alpha submission failed with statuses {response.status} and {patch_response.status}")

    def _request_json(self, method: str, path: str, *, json_body: Any | None = None) -> Any:
        response = self._request(method, path, json_body=json_body)
        if response.status >= 400:
            details = _format_error_details(response.body)
            raise ApiResponseError(
                f"Request {method} {path} failed with status {response.status}{details}",
                status=response.status,
                body=response.body,
                headers=response.headers,
            )
        return response.body

    def _request(self, method: str, path: str, *, json_body: Any | None = None) -> ResponseData:
        if not self._authenticated and path != "/authentication":
            self.authenticate()
        response = self.transport.request(method, self._url(path), json_body=json_body)
        if response.status == 401 and path != "/authentication":
            self.authenticate()
            response = self.transport.request(method, self._url(path), json_body=json_body)
        if response.status in {429, 500, 502, 503, 504} and path != "/authentication":
            retry_after = response.headers.get("Retry-After") or response.headers.get("retry-after")
            try:
                delay = int(retry_after) if retry_after else self.config.retry_backoff_seconds
            except ValueError:
                delay = self.config.retry_backoff_seconds
            time.sleep(max(delay, 0))
            response = self.transport.request(method, self._url(path), json_body=json_body)
        return response

    def _url(self, path: str) -> str:
        return urljoin(f"{self.config.base_url}/", path.lstrip("/"))


def _extract_results(body: Any) -> list[dict[str, Any]]:
    if isinstance(body, list):
        return [item for item in body if isinstance(item, dict)]
    if isinstance(body, dict):
        for key in ("results", "items", "data"):
            value = body.get(key)
            if isinstance(value, list):
                return [item for item in value if isinstance(item, dict)]
    return []


def _normalize_dict(body: Any) -> dict[str, Any]:
    return body if isinstance(body, dict) else {"raw": body}


def _format_error_details(body: Any) -> str:
    if body is None:
        return ""
    if isinstance(body, str):
        snippet = body.strip()
        return f": {snippet[:240]}" if snippet else ""
    try:
        serialized = json.dumps(body, ensure_ascii=False)
    except TypeError:
        serialized = str(body)
    return f": {serialized[:240]}" if serialized else ""
