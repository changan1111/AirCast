"""No-Docker setup: the API serves the built web screens itself, safely."""
import importlib

import pytest
from fastapi.testclient import TestClient

from app.config import get_settings


@pytest.fixture
def web(tmp_path, monkeypatch):
    (tmp_path / "assets").mkdir()
    (tmp_path / "index.html").write_text("<!doctype html><title>AirCast</title>")
    (tmp_path / "assets" / "app-123.js").write_text("console.log(1)")
    (tmp_path.parent / "secret.txt").write_text("TOP SECRET")
    monkeypatch.setattr(get_settings(), "frontend_dir", str(tmp_path))
    import app.main as m
    m = importlib.reload(m)
    yield TestClient(m.app)
    monkeypatch.setattr(get_settings(), "frontend_dir", "")
    importlib.reload(m)


def test_screens_assets_and_spa_routes(web):
    r = web.get("/")
    assert r.status_code == 200 and "AirCast" in r.text and r.headers["cache-control"] == "no-cache"
    assert "script-src 'self'" in r.headers["content-security-policy"] and "frame-ancestors 'none'" in r.headers["content-security-policy"]
    assert web.get("/live").text == r.text and web.get("/exports/17").text == r.text                       # screens are routed in the browser
    a = web.get("/assets/app-123.js")
    assert a.status_code == 200 and "immutable" in a.headers["cache-control"] and a.text == "console.log(1)"


def test_nothing_outside_the_screens_folder_is_served(web):
    for p in ("/../secret.txt", "/%2e%2e/secret.txt", "/..%2fsecret.txt", "/assets/../../secret.txt", "/%2e%2e%2f%2e%2e%2fetc/passwd"):
        r = web.get(p)
        assert "TOP SECRET" not in r.text and "root:" not in r.text, p


def test_api_routes_still_win_and_unknown_api_paths_are_json_404(web):
    assert web.get("/api/health").json()["ok"] is True
    r = web.get("/api/nope")
    assert r.status_code == 404 and r.json() == {"detail": "not found"}
    assert web.get("/api/live").status_code == 401
    assert "content-security-policy" not in web.get("/api/health").headers                                    # API answers carry no page policy
