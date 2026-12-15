from starlette.applications import Starlette
from starlette.routing import Mount
from starlette.testclient import TestClient

from landppt.web.static_assets import IMMUTABLE, build_static_app


def _client(tmp_path):
    (tmp_path / "antd" / "chunks").mkdir(parents=True)
    (tmp_path / "antd" / "chunks" / "home-CDXraydI.js").write_text("x" * 4000)
    (tmp_path / "antd" / "app.js").write_text("y" * 4000)
    (tmp_path / "logo.png").write_bytes(b"\x89PNG" + b"z" * 4000)
    app = Starlette(routes=[Mount("/static", build_static_app(str(tmp_path)), name="static")])
    return TestClient(app)


def test_hashed_bundles_are_gzipped_and_cached_long_term(tmp_path):
    r = _client(tmp_path).get("/static/antd/chunks/home-CDXraydI.js", headers={"Accept-Encoding": "gzip"})
    assert r.status_code == 200
    assert r.headers["content-encoding"] == "gzip"
    assert r.headers["cache-control"] == IMMUTABLE
    assert r.text == "x" * 4000


def test_unhashed_entry_keeps_revalidation(tmp_path):
    r = _client(tmp_path).get("/static/antd/app.js", headers={"Accept-Encoding": "gzip"})
    assert r.headers["content-encoding"] == "gzip"
    assert "cache-control" not in r.headers


def test_binaries_and_range_requests_are_not_gzipped(tmp_path):
    client = _client(tmp_path)
    png = client.get("/static/logo.png", headers={"Accept-Encoding": "gzip"})
    assert "content-encoding" not in png.headers
    ranged = client.get(
        "/static/antd/app.js", headers={"Accept-Encoding": "gzip", "Range": "bytes=0-9"}
    )
    assert ranged.status_code == 206
    assert "content-encoding" not in ranged.headers


def test_static_mount_still_builds_urls(tmp_path):
    app = _client(tmp_path).app
    assert app.url_path_for("static", path="/logo.png") == "/static/logo.png"
