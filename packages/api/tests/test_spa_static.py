"""Tests for the SPA static file handler."""

from pathlib import Path

import pytest
from starlette.exceptions import HTTPException
from starlette.types import Scope
from yubal_api.api.app import SPAStaticFiles

SCOPE: Scope = {"type": "http", "method": "GET", "headers": []}


@pytest.fixture
def spa(tmp_path: Path) -> SPAStaticFiles:
    (tmp_path / "index.html").write_text(
        '<html><head><base href="/" /><title>ÿubal ♪</title></head></html>',
        encoding="utf-8",
    )
    (tmp_path / "app.js").write_text("console.log(1)", encoding="utf-8")
    return SPAStaticFiles(base_path="/yubal", directory=tmp_path, html=True)


def body_of(response: object) -> str:
    body = getattr(response, "body", b"")
    assert isinstance(body, bytes)
    return body.decode("utf-8")


@pytest.mark.enable_socket
class TestSPAStaticFiles:
    @pytest.mark.asyncio
    async def test_serves_index_with_base_path(self, spa: SPAStaticFiles) -> None:
        response = await spa.get_response(".", SCOPE)

        assert response.status_code == 200
        assert '<base href="/yubal/">' in body_of(response)
        # index.html is UTF-8 whatever the locale of the host
        assert "ÿubal ♪" in body_of(response)

    @pytest.mark.asyncio
    async def test_serves_assets(self, spa: SPAStaticFiles) -> None:
        response = await spa.get_response("app.js", SCOPE)

        assert response.status_code == 200

    @pytest.mark.asyncio
    async def test_unknown_route_falls_back_to_index(self, spa: SPAStaticFiles) -> None:
        response = await spa.get_response("subscriptions", SCOPE)

        assert response.status_code == 200
        assert "<base" in body_of(response)

    @pytest.mark.asyncio
    @pytest.mark.parametrize("path", ["api", "api/nope", "api/a/b"])
    async def test_unknown_api_path_is_not_found(
        self, spa: SPAStaticFiles, path: str
    ) -> None:
        with pytest.raises(HTTPException) as exc_info:
            await spa.get_response(path, SCOPE)

        assert exc_info.value.status_code == 404
