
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

def test_user_data_isolation(tmp_path, monkeypatch):
    monkeypatch.setenv("DB_PATH", str(tmp_path / "isolation.db"))

    with TestClient(app) as c:

        # Register and log in User 1
        headers1 = get_auth_headers(c)

        # User 1 creates a meeting
        response = c.post(
            "/api/meetings",
            json={
                "title": "Private Meeting",
                "transcript": "Prepare the project report by Friday."
            },
            headers=headers1
        )

        assert response.status_code == 200
        meeting_id = response.json()["id"]

        # Register and log in User 2
        email = "second_test@example.com"
        password = "TestPassword123"

        c.post(
            "/api/register",
            json={"email": email, "password": password}
        )

        login = c.post(
            "/api/login",
            data={"username": email, "password": password}
        )

        assert login.status_code == 200

        headers2 = {
            "Authorization": f"Bearer {login.json()['access_token']}"
        }

        # User 2 must not access User 1's meeting
        response = c.get(
            f"/api/meetings/{meeting_id}",
            headers=headers2
        )

        assert response.status_code == 404

def test_workspace_flow(tmp_path, monkeypatch):
    monkeypatch.setenv("DB_PATH", str(tmp_path / "workspace.db"))

    # Prevent real emails during testing
    monkeypatch.setattr(
        main_module,
        "send_email",
        lambda *args: True
    )

    with TestClient(app) as c:

        # User 1: Workspace admin
        admin_headers = get_auth_headers(c)

        workspace_response = c.post(
            "/api/workspaces",
            json={"name": "Test Workspace"},
            headers=admin_headers
        )

        assert workspace_response.status_code == 200
        workspace_id = workspace_response.json()["id"]

        # Register User 2
        email = "workspace_member@example.com"
        password = "TestPassword123"

        response = c.post(
            "/api/register",
            json={"email": email, "password": password}
        )
        assert response.status_code == 200

        login = c.post(
            "/api/login",
            data={"username": email, "password": password}
        )
        assert login.status_code == 200

        member_headers = {
            "Authorization": f"Bearer {login.json()['access_token']}"
        }

        # Admin invites User 2
        invite = c.post(
            f"/api/workspaces/{workspace_id}/invite",
            json={"email": email},
            headers=admin_headers
        )

        assert invite.status_code == 200
        assert invite.json()["email_sent"] is True

        token = invite.json()["invitation_token"]

        # User 2 accepts invitation
        accept = c.post(
            "/api/workspaces/accept-invitation",
            json={"token": token},
            headers=member_headers
        )

        assert accept.status_code == 200

        # Verify workspace membership
        members = c.get(
            f"/api/workspaces/{workspace_id}/members",
            headers=member_headers
        )

        assert members.status_code == 200
        assert len(members.json()) == 2

        # Admin creates a shared meeting
        meeting = c.post(
            "/api/meetings",
            json={
                "title": "Shared Meeting",
                "transcript": "Prepare the deployment report by Friday.",
                "workspace_id": workspace_id
            },
            headers=admin_headers
        )

        assert meeting.status_code == 200
        meeting_id = meeting.json()["id"]

        # Member can access shared meeting
        shared = c.get(
            f"/api/meetings/{meeting_id}",
            headers=member_headers
        )

        assert shared.status_code == 200

        # Register User 3: Non-member
        email3 = "outsider@example.com"

        c.post(
            "/api/register",
            json={
                "email": email3,
                "password": password
            }
        )

        login3 = c.post(
            "/api/login",
            data={
                "username": email3,
                "password": password
            }
        )

        outsider_headers = {
            "Authorization": f"Bearer {login3.json()['access_token']}"
        }

        # Non-member cannot access workspace members
        response = c.get(
            f"/api/workspaces/{workspace_id}/members",
            headers=outsider_headers
        )

        assert response.status_code == 403

        # Non-member cannot access shared meeting
        response = c.get(
            f"/api/meetings/{meeting_id}",
            headers=outsider_headers
        )

        assert response.status_code == 404