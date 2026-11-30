from fastapi.testclient import TestClient

from app.main import create_app

from test_auth import BASE, context  # noqa: F401


def test_hosted_frontend_preserves_api_routing(context, tmp_path):
    frontend = tmp_path / "dist"
    assets = frontend / "assets"
    assets.mkdir(parents=True)
    (frontend / "index.html").write_text("<title>SkipQ</title>", encoding="utf-8")
    (assets / "index-test.js").write_text("export {}", encoding="utf-8")
    app = create_app(context[0], frontend_dir=frontend)

    with TestClient(app, base_url=BASE) as client:
        for path in ("/", "/admin/menu", "/pos", "/order/demo-shop?sig=demo&exp=60"):
            response = client.get(path)
            assert response.status_code == 200
            assert response.headers["cache-control"] == "no-cache"
            assert "<title>SkipQ</title>" in response.text

        assert client.get("/assets/index-test.js").text == "export {}"
        assert client.get("/assets/missing.js").status_code == 404
        assert client.get("/api/order/session").status_code == 401
        assert client.get("/api/does-not-exist").status_code == 404
        assert client.get("/healthz").json() == {"status": "ok"}
