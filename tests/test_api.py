
from fastapi.testclient import TestClient

from backend.app.main import app


def get_auth_headers(client):
    email = "api_test@example.com"
    password = "TestPassword123"

    r = client.post(
        "/api/register",
        json={"email": email, "password": password}
    )
    assert r.status_code == 200

    r = client.post(
        "/api/login",
        data={"username": email, "password": password}
    )
    assert r.status_code == 200

    token = r.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def test_flow(tmp_path, monkeypatch):
    monkeypatch.setenv("DB_PATH", str(tmp_path / "test.db"))

    with TestClient(app) as c:
        headers = get_auth_headers(c)

        r = c.post(
            "/api/meetings",
            json={
                "title": "Sprint",
                "transcript": open("sample/transcript.txt").read()
            },
            headers=headers
        )
        assert r.status_code == 200

        tasks = r.json()["tasks"]
        assert tasks

        url = f"/api/tasks/{tasks[0]['id']}"

        assert c.patch(
            url, json={"status": "done"}, headers=headers
        ).status_code == 409

        assert c.patch(
            url, json={"approval": "approved"}, headers=headers
        ).status_code == 200

        t = c.patch(
            url, json={"status": "done"}, headers=headers
        )
        assert t.json()["status"] == "done"

        assert c.patch(
            url, json={"status": "bogus"}, headers=headers
        ).status_code == 400
