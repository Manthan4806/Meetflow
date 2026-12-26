
import io
from backend.app import main as main_module

from fastapi.testclient import TestClient

from backend.app import audio
from backend.app.main import app


def get_auth_headers(client):
    email = "features_test@example.com"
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


def test_approval_history_analytics_and_audio(tmp_path, monkeypatch):
    monkeypatch.setenv("DB_PATH", str(tmp_path / "t.db"))
    monkeypatch.setenv("UPLOAD_DIR", str(tmp_path / "up"))
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)

    monkeypatch.setattr(
        audio,
        "transcribe",
        lambda name: "Rahul will ship the build tomorrow."
    )

    with TestClient(app) as c:
        headers = get_auth_headers(c)

        d_response = c.post(
            "/api/audio",
            data={"title": "Standup"},
            files={"file": ("a.wav", io.BytesIO(b"x"), "audio/wav")},
            headers=headers
        )
        assert d_response.status_code == 200
        d = d_response.json()

        assert c.get(
            "/api/meetings", headers=headers
        ).json() == []

        m_response = c.post(
            f"/api/audio/{d['id']}/approve",
            json={"title": "Standup", "transcript": d["transcript"]},
            headers=headers
        )
        assert m_response.status_code == 200
        m = m_response.json()

        assert m["has_audio"]
        assert m["tasks"][0]["approval"] == "pending"

        audio_response = c.get(
            f"/api/meetings/{m['id']}/audio",
            headers=headers
        )
        assert audio_response.content == b"x"

        assert c.get(
            "/api/tasks", headers=headers
        ).json() == []

        task_response = c.patch(
            f"/api/tasks/{m['tasks'][0]['id']}",
            json={"approval": "approved", "due_date": None},
            headers=headers
        )
        assert task_response.status_code == 200

        assert c.get(
            "/api/tasks", headers=headers
        ).json()[0]["due_date"] is None

        assert c.get(
            "/api/analytics", headers=headers
        ).json()["tasks"] == 1

        assert c.get(
            "/api/meetings?q=ship", headers=headers
        ).json()[0]["tasks"] == 1

        assert c.delete(
            f"/api/meetings/{m['id']}",
            headers=headers
        ).status_code == 200

        assert not list((tmp_path / "up").iterdir())

        bad = c.post(
            "/api/audio",
            data={"title": "x"},
            files={"file": ("a.exe", b"x")},
            headers=headers
        )
        assert bad.status_code == 400

def test_smart_task_assignment(tmp_path, monkeypatch):
    monkeypatch.setenv("DB_PATH", str(tmp_path / "assignment.db"))

    monkeypatch.setattr(
        main_module,
        "extract",
        lambda transcript: {
            "summary": "Project planning meeting.",
            "decisions": [],
            "tasks": [{
                "description": "Prepare project report",
                "owner": "Unassigned",
                "suggested_owner": "Rahul",
                "assignment_reason": "Rahul volunteered to prepare the report.",
                "due_date": None,
                "priority": "medium"
            }]
        }
    )

    with TestClient(app) as c:
        headers = get_auth_headers(c)

        response = c.post(
            "/api/meetings",
            json={
                "title": "Project Meeting",
                "transcript": "Rahul volunteered to prepare the report."
            },
            headers=headers
        )

        assert response.status_code == 200

        task = response.json()["tasks"][0]
        task_id = task["id"]

        assert task["suggested_owner"] == "Rahul"
        assert task["owner"] == "Unassigned"

        # Accept AI suggestion
        response = c.patch(
            f"/api/tasks/{task_id}",
            json={"assignment_status": "accepted"},
            headers=headers
        )

        assert response.status_code == 200
        assert response.json()["owner"] == "Rahul"
        assert response.json()["assignment_status"] == "accepted"

        # Manually assign another person
        response = c.patch(
            f"/api/tasks/{task_id}",
            json={"owner": "Manthan"},
            headers=headers
        )

        assert response.status_code == 200
        assert response.json()["owner"] == "Manthan"
        assert response.json()["assignment_status"] == "manually_assigned"

        # Mark task as unassigned
        response = c.patch(
            f"/api/tasks/{task_id}",
            json={"assignment_status": "unassigned"},
            headers=headers
        )

        assert response.status_code == 200
        assert response.json()["owner"] == "Unassigned"

        # Reject invalid assignment status
        response = c.patch(
            f"/api/tasks/{task_id}",
            json={"assignment_status": "invalid"},
            headers=headers
        )

        assert response.status_code == 400