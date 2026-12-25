"""HTTP 安全头、CSP、Origin 校验与限流。"""

from __future__ import annotations

from fastapi.testclient import TestClient

ACCOUNT = "13800138000"
PASSWORD = "S3cret-password-!@#"


def test_html_and_security_headers(client) -> None:
    response = client.get("/")
    assert response.status_code == 200
    headers = response.headers
    csp = headers["Content-Security-Policy"]
    assert "default-src 'self'" in csp
    assert "script-src 'self'" in csp
    assert "style-src 'self'" in csp
    assert "connect-src 'self'" in csp
    assert "object-src 'none'" in csp
    assert "frame-ancestors 'none'" in csp
    assert "'unsafe-inline'" not in csp
    assert "'unsafe-eval'" not in csp
    assert headers["X-Frame-Options"] == "DENY"
    assert headers["X-Content-Type-Options"] == "nosniff"
    assert headers["Referrer-Policy"] == "no-referrer"
    assert "Permissions-Policy" in headers


def test_api_responses_are_no_store(client) -> None:
    response = client.get("/api/me")
    assert response.status_code == 401
    assert response.headers["Cache-Control"] == "no-store"
    assert response.headers["Pragma"] == "no-cache"

    response = client.post("/api/login", json={"account": ACCOUNT, "password": PASSWORD})
    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "no-store"

    response = client.get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"ok": True}
    assert response.headers["Cache-Control"] == "no-store"


def test_validation_error_also_has_security_headers(client) -> None:
    response = client.post("/api/login", json={"account": "", "password": ""})
    assert response.status_code == 400
    assert response.headers["X-Frame-Options"] == "DENY"
    assert response.headers["Cache-Control"] == "no-store"
    assert response.headers["Content-Security-Policy"].startswith("default-src 'self'")


def test_static_assets_are_local_and_served(client) -> None:
    for path in ("/static/app.css", "/static/app.js"):
        response = client.get(path)
        assert response.status_code == 200, path
        assert "http://" not in response.text
        assert "https://" not in response.text
    # favicon 的 xmlns 是 XML 命名空间声明，不是外部请求。
    favicon = client.get("/static/favicon.svg")
    assert favicon.status_code == 200
    assert "<svg" in favicon.text
    assert "href=" not in favicon.text


def test_origin_check_rejects_cross_site_login(client, helper) -> None:
    response = client.post(
        "/api/login",
        json={"account": ACCOUNT, "password": PASSWORD},
        headers={"Origin": "http://evil.example"},
    )
    assert response.status_code == 403
    assert response.json() == {"detail": "跨站请求被拒绝"}
    assert response.headers["Cache-Control"] == "no-store"
    assert helper.calls == []
    assert client.app.state.store.load("+8613800138000") is None


def test_origin_check_allows_same_origin(client, helper) -> None:
    response = client.post(
        "/api/login",
        json={"account": ACCOUNT, "password": PASSWORD},
        headers={"Origin": "http://testserver"},
    )
    assert response.status_code == 200, response.text
    assert len(helper.calls) == 2

    # 默认端口写法也视为同源；Origin 比较 Host（与部署所在的内网 HTTP 无关）。
    response = client.post(
        "/api/login",
        json={"account": ACCOUNT, "password": PASSWORD},
        headers={"Origin": "http://testserver:80"},
    )
    assert response.status_code == 200, response.text

    response = client.post(
        "/api/login",
        json={"account": ACCOUNT, "password": PASSWORD},
        headers={"Origin": "https://testserver"},
    )
    assert response.status_code == 200, response.text


def test_origin_check_rejects_other_port_and_null(client, helper) -> None:
    for origin in ("http://testserver:8080", "http://evil.example", "null"):
        response = client.post(
            "/api/login",
            json={"account": ACCOUNT, "password": PASSWORD},
            headers={"Origin": origin},
        )
        assert response.status_code == 403, origin
    assert helper.calls == []


def test_origin_check_applies_to_step_but_not_readonly_me(logged_in_client, helper) -> None:
    helper.calls.clear()
    response = logged_in_client.post(
        "/api/step", json={"step": 20000}, headers={"Origin": "http://evil.example"}
    )
    assert response.status_code == 403
    assert helper.calls == []

    response = logged_in_client.get("/api/me", headers={"Origin": "http://evil.example"})
    assert response.status_code == 200


def test_login_rate_limit_returns_429_with_retry_after(make_client, helper, do_login) -> None:
    client = make_client(login_rate_limit=2)
    helper.login_responses = [(None, "bad")] * 5

    first = do_login(client)
    second = do_login(client)
    assert first.status_code == 401
    assert second.status_code == 401

    third = do_login(client)
    assert third.status_code == 429
    assert "Retry-After" in third.headers
    retry_after = int(third.headers["Retry-After"])
    assert 1 <= retry_after <= 60
    assert "操作过于频繁" in third.json()["detail"]
    assert third.headers["Cache-Control"] == "no-store"
    assert third.headers["X-Frame-Options"] == "DENY"
    # 第三次请求在到达上游前就被拦截。
    assert len([c for c in helper.calls if c[0] == "login_access_token"]) == 2

    fourth = do_login(client)
    assert fourth.status_code == 429


def test_login_rate_limit_is_per_client_ip(make_client, helper, do_login) -> None:
    client = make_client(login_rate_limit=1)
    helper.login_responses = [(None, "bad")] * 5
    assert do_login(client).status_code == 401
    assert do_login(client).status_code == 429

    other_ip_client = TestClient(
        client.app, base_url="http://testserver", client=("192.0.2.55", 50000)
    )
    response = do_login(other_ip_client)
    assert response.status_code == 401


def test_step_rate_limit_returns_429_with_retry_after(make_client, helper, do_login) -> None:
    client = make_client(step_rate_limit=2)
    assert do_login(client).status_code == 200
    helper.calls.clear()

    assert client.post("/api/step", json={"step": 1000}).status_code == 200
    assert client.post("/api/step", json={"step": 2000}).status_code == 200

    third = client.post("/api/step", json={"step": 3000})
    assert third.status_code == 429
    assert 1 <= int(third.headers["Retry-After"]) <= 60
    assert "操作过于频繁" in third.json()["detail"]
    assert third.headers["Cache-Control"] == "no-store"
    assert third.headers["X-Frame-Options"] == "DENY"
    assert len([c for c in helper.calls if c[0] == "post_fake_brand_data"]) == 2
