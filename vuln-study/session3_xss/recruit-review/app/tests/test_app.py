import importlib
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "recruit.db"))
    monkeypatch.setenv("FLAG", "ASC{test_flag}")
    monkeypatch.setenv("ADMIN_BOT_TOKEN", "test-token")
    import app as app_module

    importlib.reload(app_module)
    app_module.app.config.update(TESTING=True)
    return app_module.app.test_client(), app_module


def login_guest(client):
    return client.post(
        "/login", data={"username": "guest", "password": "guest"}, follow_redirects=False
    )


def test_weak_filter_strips_script_but_keeps_onerror(client):
    _, app_module = client
    filtered = app_module.weak_filter('<script>alert(1)</script><img src=x onerror=alert(1)>')
    assert "<script>" not in filtered
    assert "onerror=alert(1)" in filtered  # 이벤트 속성은 걸러지지 않는다


def test_login_sets_non_flag_cookie(client):
    http, _ = client
    response = login_guest(http)
    cookies = response.headers.getlist("Set-Cookie")
    assert any("sid=guest-" in cookie for cookie in cookies)
    assert not any("flag=" in cookie for cookie in cookies)


def test_bot_login_requires_token(client):
    http, _ = client
    assert http.get("/bot-login?token=wrong").status_code == 403
    ok = http.get("/bot-login?token=test-token")
    cookies = ok.headers.getlist("Set-Cookie")
    # 운영진 쿠키에는 FLAG가 들어 있고 HttpOnly 가 아니다.
    assert any("flag=ASC{test_flag}" in cookie for cookie in cookies)
    assert all("HttpOnly" not in cookie for cookie in cookies if "flag=" in cookie)


def test_review_page_reflects_stored_payload(client):
    http, _ = client
    login_guest(http)
    payload = '<img src=x onerror="fetch(1)">'
    http.post("/apply", data={"name": "김지원", "intro": payload})
    # 방금 제출한 지원서(2027-014)를 운영진 검토 템플릿으로 연다.
    page = http.get("/admin/review/2027-014")
    assert page.status_code == 200
    assert b'onerror="fetch(1)"' in page.data  # 저장형 XSS: 입력이 그대로 출력됨
