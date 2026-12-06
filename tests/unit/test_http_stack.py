"""Request context, security headers, problem details, CORS and body limits on a minimal app."""

from collections.abc import AsyncIterator, Callable

import httpx
import pytest
from fastapi import FastAPI
from pydantic import BaseModel, ConfigDict, Field

from assetflow.platform.config import Settings
from assetflow.platform.errors import ProblemError
from assetflow.platform.http import install_http_stack


class Payload(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    title: str = Field(max_length=10)


@pytest.fixture
def client(make_settings: Callable[..., Settings]) -> httpx.AsyncClient:
    app = FastAPI()
    install_http_stack(app, make_settings(max_body_bytes=2048))

    @app.get("/ok")
    async def ok() -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/items")
    async def create(payload: Payload) -> Payload:
        return payload

    @app.get("/teapot")
    async def teapot() -> None:
        raise ProblemError(418, "demo.teapot", "I am a teapot", extra={"hint": "brew"})

    @app.get("/boom")
    async def boom() -> None:
        raise RuntimeError("secret internal detail")

    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    return httpx.AsyncClient(transport=transport, base_url="http://test")


async def test_security_headers_and_request_id(client: httpx.AsyncClient) -> None:
    response = await client.get("/ok")
    assert response.status_code == 200
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "DENY"
    assert "default-src 'none'" in response.headers["content-security-policy"]
    assert len(response.headers["x-request-id"]) >= 8
    assert "strict-transport-security" not in response.headers  # not prod


async def test_inbound_request_id_is_kept_only_if_well_formed(client: httpx.AsyncClient) -> None:
    good = await client.get("/ok", headers={"X-Request-ID": "abc-12345-def"})
    assert good.headers["x-request-id"] == "abc-12345-def"
    bad = await client.get("/ok", headers={"X-Request-ID": "x\ninjected log line"})
    assert bad.headers["x-request-id"] != "x\ninjected log line"


async def test_unknown_route_returns_problem_json(client: httpx.AsyncClient) -> None:
    response = await client.get("/nope")
    body = response.json()
    assert response.status_code == 404
    assert response.headers["content-type"] == "application/problem+json"
    assert body["code"] == "http.404"
    assert body["request_id"] == response.headers["x-request-id"]


async def test_custom_problem_error(client: httpx.AsyncClient) -> None:
    body = (await client.get("/teapot")).json()
    assert body["status"] == 418
    assert body["code"] == "demo.teapot"
    assert body["hint"] == "brew"
    assert body["instance"] == "/teapot"


async def test_validation_error_has_json_pointers_and_no_input_echo(
    client: httpx.AsyncClient,
) -> None:
    response = await client.post("/items", json={"title": "x" * 50, "extra": "field"})
    body = response.json()
    assert response.status_code == 422
    assert body["code"] == "request.validation_failed"
    pointers = {error["pointer"] for error in body["errors"]}
    assert {"/title", "/extra"} <= pointers
    assert "xxxxx" not in response.text


async def test_unhandled_exception_is_generic(client: httpx.AsyncClient) -> None:
    response = await client.get("/boom")
    assert response.status_code == 500
    assert response.json()["code"] == "server.internal_error"
    assert "secret internal detail" not in response.text


async def test_body_over_content_length_limit_is_rejected(client: httpx.AsyncClient) -> None:
    response = await client.post("/items", content=b"x" * 5000)
    assert response.status_code == 413
    assert response.json()["code"] == "request.too_large"


async def test_streamed_body_over_limit_is_rejected(client: httpx.AsyncClient) -> None:
    async def chunks() -> AsyncIterator[bytes]:
        for _ in range(10):
            yield b"x" * 500

    response = await client.post(
        "/items", content=chunks(), headers={"Content-Type": "application/json"}
    )
    assert response.status_code == 413


async def test_cors_allows_only_listed_origins(client: httpx.AsyncClient) -> None:
    allowed = await client.get("/ok", headers={"Origin": "http://localhost:5173"})
    assert allowed.headers["access-control-allow-origin"] == "http://localhost:5173"
    assert allowed.headers["access-control-allow-credentials"] == "true"
    denied = await client.get("/ok", headers={"Origin": "https://evil.example"})
    assert "access-control-allow-origin" not in denied.headers
