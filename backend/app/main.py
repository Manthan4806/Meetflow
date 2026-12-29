
import json
import sqlite3
import secrets
from datetime import datetime, timedelta, timezone
from pathlib import Path

from dotenv import load_dotenv

# Load SECRET_KEY before importing auth.py
load_dotenv()

from fastapi import Depends, FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from fastapi.security import OAuth2PasswordRequestForm
from fastapi.staticfiles import StaticFiles

from . import audio
from .auth import hash_password, verify_password, create_access_token
from .auth_schemas import UserRegister, UserOut, Token
from .dependencies import get_current_user
from .db import get_conn, init_db
from .extractor import extract
from .schemas import (
    MeetingIn,
    MeetingOut,
    TaskOut,
    TaskUpdate,
    TaskCommentCreate,
    TaskCommentOut,
    WorkspaceInvite
)
from .notifications import send_email


VALID_STATUS = {"todo", "in_progress", "done"}
VALID_APPROVAL = {"pending", "approved", "rejected"}
VALID_PRIORITY = {"low", "medium", "high"}

FRONTEND = Path(__file__).resolve().parents[2] / "frontend"

app = FastAPI(title="Meeting-to-Execution Platform")


@app.on_event("startup")
def _startup():
    init_db()


# ---------------- AUTHENTICATION ----------------

@app.post("/api/register", response_model=UserOut)
def register(body: UserRegister):
    email = str(body.email).strip().lower()
    hashed = hash_password(body.password)

    with get_conn() as conn:
        user_count = conn.execute(
            "SELECT COUNT(*) FROM users"
        ).fetchone()[0]

        try:
            cur = conn.execute(
                "INSERT INTO users(email, hashed_password) VALUES (?, ?)",
                (email, hashed)
            )
        except sqlite3.IntegrityError:
            raise HTTPException(409, "Email is already registered")

        user_id = cur.lastrowid

        # Give the first registered user ownership of legacy data.
        if user_count == 0:
            conn.execute(
                "UPDATE meetings SET user_id=? WHERE user_id IS NULL",
                (user_id,)
            )
            conn.execute(
                "UPDATE audio_drafts SET user_id=? WHERE user_id IS NULL",
                (user_id,)
            )

        return {"id": user_id, "email": email}


@app.post("/api/login", response_model=Token)
def login(form: OAuth2PasswordRequestForm = Depends()):
    email = form.username.strip().lower()

    with get_conn() as conn:
        user = conn.execute(
            "SELECT * FROM users WHERE email=? COLLATE NOCASE",
            (email,)
        ).fetchone()

    if not user or not verify_password(
        form.password, user["hashed_password"]
    ):
        raise HTTPException(
            status_code=401,
            detail="Incorrect email or password",
            headers={"WWW-Authenticate": "Bearer"}
        )

    return {
        "access_token": create_access_token(user["id"]),
        "token_type": "bearer"
    }


@app.get("/api/me", response_model=UserOut)
def get_me(current_user: dict = Depends(get_current_user)):
    return current_user

# ---------------- WORKSPACE MANAGEMENT ----------------

@app.post("/api/workspaces")
def create_workspace(
    body: dict,
    current_user: dict = Depends(get_current_user)
):
    name = body.get("name", "").strip()

    if not name:
        raise HTTPException(400, "Workspace name is required")

    with get_conn() as conn:
        cur = conn.execute(
            """
            INSERT INTO workspaces (name, created_by)
            VALUES (?, ?)
            """,
            (name, current_user["id"])
        )

        workspace_id = cur.lastrowid

        conn.execute(
            """
            INSERT INTO workspace_members
            (workspace_id, user_id, role)
            VALUES (?, ?, 'admin')
            """,
            (workspace_id, current_user["id"])
        )

        return {
            "id": workspace_id,
            "name": name,
            "created_by": current_user["id"],
            "role": "admin",
            "message": "Workspace created successfully"
        }


@app.get("/api/workspaces")
def get_workspaces(
    current_user: dict = Depends(get_current_user)
):
    with get_conn() as conn:
        workspaces = conn.execute(
            """
            SELECT
                w.id,
                w.name,
                w.created_by,
                w.created_at,
                wm.role
            FROM workspaces w
            JOIN workspace_members wm
                ON w.id = wm.workspace_id
            WHERE wm.user_id = ?
            ORDER BY w.id DESC
            """,
            (current_user["id"],)
        ).fetchall()

        return [dict(workspace) for workspace in workspaces]

@app.get("/api/workspaces/{workspace_id}/members")
def list_workspace_members(
    workspace_id: int,
    current_user: dict = Depends(get_current_user)
):
    with get_conn() as conn:

        # Check whether the current user belongs to this workspace.
        membership = conn.execute(
            """
            SELECT id
            FROM workspace_members
            WHERE workspace_id=? AND user_id=?
            """,
            (workspace_id, current_user["id"])
        ).fetchone()

        if not membership:
            raise HTTPException(
                403,
                "You are not a member of this workspace"
            )

        members = conn.execute(
            """
            SELECT
                u.id,
                u.email,
                wm.role,
                wm.joined_at
            FROM workspace_members wm
            JOIN users u ON u.id = wm.user_id
            WHERE wm.workspace_id=?
            ORDER BY
                CASE WHEN wm.role='admin' THEN 0 ELSE 1 END,
                wm.joined_at
            """,
            (workspace_id,)
        ).fetchall()

        return [dict(member) for member in members]

@app.post("/api/workspaces/{workspace_id}/invite")
def invite_workspace_member(
    workspace_id: int,
    body: WorkspaceInvite,
    current_user: dict = Depends(get_current_user)
):
    email = str(body.email).strip().lower()

    if email == current_user["email"].lower():
        raise HTTPException(
            400,
            "You are already a member of this workspace"
        )

    with get_conn() as conn:
        # Only workspace admins can invite members.
        membership = conn.execute(
            """
            SELECT role
            FROM workspace_members
            WHERE workspace_id=? AND user_id=?
            """,
            (workspace_id, current_user["id"])
        ).fetchone()

        if not membership or membership["role"] != "admin":
            raise HTTPException(
                403,
                "Only workspace admins can invite members"
            )

        existing_user = conn.execute(
            "SELECT id FROM users WHERE email=? COLLATE NOCASE",
            (email,)
        ).fetchone()

        if not existing_user:
            raise HTTPException(
                404,
                "This email is not registered in MeetFlow yet"
            )

        existing_member = conn.execute(
            """
            SELECT id FROM workspace_members
            WHERE workspace_id=? AND user_id=?
            """,
            (workspace_id, existing_user["id"])
        ).fetchone()

        if existing_member:
            raise HTTPException(
                409,
                "This user is already a workspace member"
            )

        pending = conn.execute(
            """
            SELECT id FROM workspace_invitations
            WHERE workspace_id=? AND email=? COLLATE NOCASE
              AND status='pending'
            """,
            (workspace_id, email)
        ).fetchone()

        if pending:
            raise HTTPException(
                409,
                "An invitation is already pending for this email"
            )

        token = secrets.token_urlsafe(32)
        expires_at = (
            datetime.now(timezone.utc) + timedelta(days=7)
        ).isoformat()

        conn.execute(
            """
            INSERT INTO workspace_invitations
            (workspace_id, email, invited_by, token, expires_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                workspace_id,
                email,
                current_user["id"],
                token,
                expires_at
            )
        )

        workspace = conn.execute(
            "SELECT name FROM workspaces WHERE id=?",
            (workspace_id,)
        ).fetchone()

    # Invitation email will be connected in the next step.
        email_subject = f"You have been invited to {workspace['name']}"

    email_body = f"""
Hello,

You have been invited to join the workspace "{workspace['name']}"
on MeetFlow.

Your invitation details:

Workspace: {workspace['name']}
Invitation Token: {token}

To accept this invitation:

1. Log in to your MeetFlow account.
2. Use the invitation token to accept the workspace invitation.

This invitation expires in 7 days.

Regards,
MeetFlow Team
"""

    email_sent = send_email(
        email,
        email_subject,
        email_body
    )

    return {
        "message": "Invitation created successfully",
        "workspace": workspace["name"],
        "invited_email": email,
        "email_sent": email_sent,
        "invitation_token": token,
        "expires_at": expires_at
    }

@app.post("/api/workspaces/accept-invitation")
def accept_workspace_invitation(
    body: dict,
    current_user: dict = Depends(get_current_user)
):
    token = body.get("token", "").strip()

    if not token:
        raise HTTPException(400, "Invitation token is required")

    with get_conn() as conn:
        invitation = conn.execute(
            """
            SELECT *
            FROM workspace_invitations
            WHERE token=? AND status='pending'
            """,
            (token,)
        ).fetchone()

        if not invitation:
            raise HTTPException(
                404,
                "Invalid or already used invitation"
            )

        if invitation["email"].lower() != current_user["email"].lower():
            raise HTTPException(
                403,
                "This invitation belongs to another email"
            )

        expires_at = datetime.fromisoformat(invitation["expires_at"])

        if datetime.now(timezone.utc) > expires_at:
            conn.execute(
                """
                UPDATE workspace_invitations
                SET status='expired'
                WHERE id=?
                """,
                (invitation["id"],)
            )
            raise HTTPException(400, "Invitation has expired")

        conn.execute(
            """
            INSERT INTO workspace_members
            (workspace_id, user_id, role)
            VALUES (?, ?, 'member')
            """,
            (invitation["workspace_id"], current_user["id"])
        )

        conn.execute(
            """
            UPDATE workspace_invitations
            SET status='accepted', accepted_at=?
            WHERE id=?
            """,
            (
                datetime.now(timezone.utc).isoformat(),
                invitation["id"]
            )
        )

    return {
        "message": "Workspace invitation accepted successfully",
        "workspace_id": invitation["workspace_id"],
        "role": "member"
    }


# ---------------- MEETING HELPERS ----------------



def _meeting(conn, meeting_id: int, user_id: int) -> MeetingOut:
    m = conn.execute(
        """
        SELECT *
        FROM meetings
        WHERE id=?
          AND (
              user_id=?
              OR EXISTS (
                  SELECT 1
                  FROM workspace_members wm
                  WHERE wm.workspace_id = meetings.workspace_id
                    AND wm.user_id = ?
              )
          )
        """,
        (meeting_id, user_id, user_id)
    ).fetchone()

    if not m:
        raise HTTPException(404, "Meeting not found")

    tasks = conn.execute(
        """
        SELECT *
        FROM tasks
        WHERE meeting_id=?
        ORDER BY id
        """,
        (meeting_id,)
    ).fetchall()

    return MeetingOut(
        id=m["id"],
        title=m["title"],
        summary=m["summary"],
        discussion_points=json.loads(m["discussion_points"] or "[]"),
        decisions=json.loads(m["decisions"] or "[]"),
        risks=json.loads(m["risks"] or "[]"),
        deadlines=json.loads(m["deadlines"] or "[]"),
        tasks=[TaskOut(**dict(t)) for t in tasks],
        transcript=m["transcript"],
        created_at=m["created_at"],
        has_audio=bool(m["audio_file"])
    )





def _insert_meeting(
    conn,
    user_id: int,
    title: str,
    transcript: str,
    result: dict,
    audio_file: str | None = None,
    workspace_id: int | None = None
) -> MeetingOut:

    cur = conn.execute(
        """INSERT INTO meetings
           (user_id, title, transcript, summary, decisions,
            discussion_points, risks, deadlines, audio_file, workspace_id)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            user_id,
            title,
            transcript,
            result.get("summary", ""),
            json.dumps(result.get("decisions", [])),
            json.dumps(result.get("discussion_points", [])),
            json.dumps(result.get("risks", [])),
            json.dumps(result.get("deadlines", [])),
            audio_file,
            workspace_id
        )
    )

    mid = cur.lastrowid

    for t in result.get("tasks", []):
        owner = t.get("owner") or "Unassigned"
        suggested_owner = t.get("suggested_owner")

        if owner != "Unassigned":
            suggested_owner = None
            assignment_status = "explicit"
        elif suggested_owner:
            assignment_status = "pending"
        else:
            assignment_status = "unassigned"

        conn.execute(
            """INSERT INTO tasks
               (meeting_id, description, owner, due_date, priority,
                approval, suggested_owner, assignment_reason,
                assignment_status)
               VALUES (?, ?, ?, ?, ?, 'pending', ?, ?, ?)""",
            (
                mid,
                t["description"],
                owner,
                t.get("due_date"),
                t.get("priority", "medium"),
                suggested_owner,
                t.get("assignment_reason"),
                assignment_status
            )
        )

    return _meeting(conn, mid, user_id)


# ---------------- MEETINGS ----------------




@app.post("/api/meetings", response_model=MeetingOut)
def create_meeting(
    body: MeetingIn,
    current_user: dict = Depends(get_current_user)
):
    result = extract(body.transcript)

    with get_conn() as conn:
        if body.workspace_id is not None:
            membership = conn.execute(
                """
                SELECT id
                FROM workspace_members
                WHERE workspace_id=? AND user_id=?
                """,
                (body.workspace_id, current_user["id"])
            ).fetchone()

            if not membership:
                raise HTTPException(
                    403,
                    "You are not a member of this workspace"
                )

        return _insert_meeting(
            conn,
            current_user["id"],
            body.title,
            body.transcript,
            result,
            workspace_id=body.workspace_id
        )
@app.get("/api/meetings")
def list_meetings(
    q: str = "",
    current_user: dict = Depends(get_current_user)
):
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT
                m.id,
                m.title,
                m.created_at,
                m.audio_file IS NOT NULL AS has_audio,
                COUNT(t.id) AS tasks,
                COALESCE(SUM(t.approval='pending'), 0) AS pending,
                COALESCE(
                    SUM(t.approval='approved' AND t.status='done'),
                    0
                ) AS done
            FROM meetings m
            LEFT JOIN tasks t ON t.meeting_id = m.id
            WHERE (
                m.user_id=?
                OR EXISTS (
                    SELECT 1
                    FROM workspace_members wm
                    WHERE wm.workspace_id = m.workspace_id
                      AND wm.user_id = ?
                )
            )
            AND (
                instr(
                    lower(m.title || ' ' || m.transcript),
                    lower(?)
                ) > 0
                OR ? = ''
            )
            GROUP BY m.id
            ORDER BY m.id DESC
            """,
            (
                current_user["id"],
                current_user["id"],
                q,
                q
            )
        ).fetchall()

        return [dict(r) for r in rows]

@app.get("/api/meetings/{meeting_id}", response_model=MeetingOut)
def get_meeting(
    meeting_id: int,
    current_user: dict = Depends(get_current_user)
):
    with get_conn() as conn:
        return _meeting(conn, meeting_id, current_user["id"])



@app.get("/api/meetings/{meeting_id}/audio")
def meeting_audio(
    meeting_id: int,
    current_user: dict = Depends(get_current_user)
):
    return _audio_response(
        "meetings",
        meeting_id,
        current_user["id"]
    )

@app.delete("/api/meetings/{meeting_id}")
def delete_meeting(
    meeting_id: int,
    current_user: dict = Depends(get_current_user)
):
    with get_conn() as conn:
        row = conn.execute(
            "SELECT audio_file FROM meetings WHERE id=? AND user_id=?",
            (meeting_id, current_user["id"])
        ).fetchone()

        if not row:
            raise HTTPException(404, "Meeting not found")

        conn.execute(
            "DELETE FROM meetings WHERE id=? AND user_id=?",
            (meeting_id, current_user["id"])
        )

    audio.remove(row["audio_file"])
    return {"ok": True}


# ---------------- AUDIO ----------------


def _audio_response(table: str, row_id: int, user_id: int):
    if table not in {"meetings", "audio_drafts"}:
        raise HTTPException(400, "Invalid audio source")

    with get_conn() as conn:

        if table == "meetings":
            row = conn.execute(
                """
                SELECT audio_file
                FROM meetings
                WHERE id=?
                  AND (
                      user_id=?
                      OR EXISTS (
                          SELECT 1
                          FROM workspace_members wm
                          WHERE wm.workspace_id = meetings.workspace_id
                            AND wm.user_id = ?
                      )
                  )
                """,
                (row_id, user_id, user_id)
            ).fetchone()

        else:
            row = conn.execute(
                """
                SELECT audio_file
                FROM audio_drafts
                WHERE id=? AND user_id=?
                """,
                (row_id, user_id)
            ).fetchone()

    if (
        not row
        or not row["audio_file"]
        or not (audio.upload_dir() / row["audio_file"]).exists()
    ):
        raise HTTPException(404, "Audio not found")

    return FileResponse(audio.upload_dir() / row["audio_file"])


@app.post("/api/audio")
def upload_audio(
    title: str = Form(min_length=1),
    file: UploadFile = File(),
    current_user: dict = Depends(get_current_user)
):
    """Transcribe a recording and hold it as a draft."""

    try:
        name = audio.save(file.file, file.filename)
    except ValueError as e:
        raise HTTPException(400, str(e))

    try:
        transcript = audio.transcribe(name)
    except ImportError:
        audio.remove(name)
        raise HTTPException(
            503,
            "Transcription needs faster-whisper: pip install -r requirements.txt"
        )
    except Exception as e:
        audio.remove(name)
        raise HTTPException(422, f"Could not transcribe this file: {e}")

    if not transcript:
        audio.remove(name)
        raise HTTPException(422, "No speech detected")

    with get_conn() as conn:
        cur = conn.execute(
            """INSERT INTO audio_drafts
               (user_id, title, transcript, audio_file)
               VALUES (?, ?, ?, ?)""",
            (current_user["id"], title, transcript, name)
        )

        return {
            "id": cur.lastrowid,
            "title": title,
            "transcript": transcript
        }


@app.get("/api/audio")
def list_drafts(current_user: dict = Depends(get_current_user)):
    with get_conn() as conn:
        rows = conn.execute(
            """SELECT id, title, transcript, created_at
               FROM audio_drafts
               WHERE user_id=?
               ORDER BY id DESC""",
            (current_user["id"],)
        ).fetchall()

        return [dict(r) for r in rows]


@app.get("/api/audio/{draft_id}/file")
def draft_audio(
    draft_id: int,
    current_user: dict = Depends(get_current_user)
):
    return _audio_response("audio_drafts", draft_id, current_user["id"])


@app.post("/api/audio/{draft_id}/approve", response_model=MeetingOut)
def approve_draft(
    draft_id: int,
    body: MeetingIn,
    current_user: dict = Depends(get_current_user)
):
    user_id = current_user["id"]

    with get_conn() as conn:
        row = conn.execute(
            "SELECT audio_file FROM audio_drafts WHERE id=? AND user_id=?",
            (draft_id, user_id)
        ).fetchone()

    if not row:
        raise HTTPException(404, "Draft not found")

    result = extract(body.transcript)

    with get_conn() as conn:
        deleted = conn.execute(
            "DELETE FROM audio_drafts WHERE id=? AND user_id=?",
            (draft_id, user_id)
        )

        if deleted.rowcount == 0:
            raise HTTPException(409, "Draft was already approved or rejected")

        return _insert_meeting(
    conn,
    user_id,
    body.title,
    body.transcript,
    result,
    audio_file=row["audio_file"],
    workspace_id=body.workspace_id
)


@app.delete("/api/audio/{draft_id}")
def reject_draft(
    draft_id: int,
    current_user: dict = Depends(get_current_user)
):
    with get_conn() as conn:
        row = conn.execute(
            "SELECT audio_file FROM audio_drafts WHERE id=? AND user_id=?",
            (draft_id, current_user["id"])
        ).fetchone()

        if not row:
            raise HTTPException(404, "Draft not found")

        conn.execute(
            "DELETE FROM audio_drafts WHERE id=? AND user_id=?",
            (draft_id, current_user["id"])
        )

    audio.remove(row["audio_file"])
    return {"ok": True}


# ---------------- TASKS ----------------

@app.get("/api/tasks", response_model=list[TaskOut])

def list_tasks(
    status: str | None = None,
    owner: str | None = None,
    approval: str | None = "approved",
    current_user: dict = Depends(get_current_user)
):
    query = """
        SELECT tasks.*
        FROM tasks
        JOIN meetings ON meetings.id = tasks.meeting_id
        WHERE (
            meetings.user_id = ?
            OR EXISTS (
                SELECT 1
                FROM workspace_members wm
                WHERE wm.workspace_id = meetings.workspace_id
                AND wm.user_id = ?
            )
        )
    """

    args = [
        current_user["id"],
        current_user["id"]
    ]

    if approval:
        query += " AND tasks.approval=?"
        args.append(approval)

    if status:
        query += " AND tasks.status=?"
        args.append(status)

    if owner:
        query += " AND tasks.owner=?"
        args.append(owner)

    query += """
        ORDER BY
            tasks.due_date IS NULL,
            tasks.due_date,
            tasks.id
    """

    with get_conn() as conn:
        rows = conn.execute(query, args).fetchall()
        return [TaskOut(**dict(r)) for r in rows]




@app.patch("/api/tasks/{task_id}", response_model=TaskOut)


def update_task(
    task_id: int,
    body: TaskUpdate,
    current_user: dict = Depends(get_current_user)
):
    fields = {
        k: v
        for k, v in body.model_dump(exclude_unset=True).items()
        if v is not None or k == "due_date"
    }

    for key, allowed in (
        ("status", VALID_STATUS),
        ("approval", VALID_APPROVAL),
        ("priority", VALID_PRIORITY)
    ):
        if key in fields and fields[key] not in allowed:
            raise HTTPException(
                400, f"{key} must be one of {sorted(allowed)}"
            )

    user_id = current_user["id"]
    notifications_to_send = []

    with get_conn() as conn:
        task = conn.execute(
            """
            SELECT
                tasks.*,
                meetings.title AS meeting_title,
                meetings.workspace_id,
                users.email AS creator_email
            FROM tasks
            JOIN meetings ON meetings.id = tasks.meeting_id
            JOIN users ON users.id = meetings.user_id
            WHERE tasks.id=?
              AND (
                  meetings.user_id=?
                  OR EXISTS (
                      SELECT 1
                      FROM workspace_members wm
                      WHERE wm.workspace_id = meetings.workspace_id
                        AND wm.user_id = ?
                  )
              )
            """,
            (task_id, user_id, user_id)
        ).fetchone()

        if not task:
            raise HTTPException(404, "Task not found")

        old_owner = task["owner"]
        old_approval = task["approval"]

        # Assign the task to a registered workspace member.
        if "assigned_to_user_id" in fields:
            assigned_user_id = fields["assigned_to_user_id"]

            if not task["workspace_id"]:
                raise HTTPException(
                    400,
                    "This meeting is not linked to a workspace"
                )

            member = conn.execute(
                """
                SELECT u.id, u.email
                FROM users u
                JOIN workspace_members wm
                    ON wm.user_id = u.id
                WHERE u.id = ?
                  AND wm.workspace_id = ?
                """,
                (assigned_user_id, task["workspace_id"])
            ).fetchone()

            if not member:
                raise HTTPException(
                    400,
                    "The selected user is not a member of this workspace"
                )

            fields["owner"] = member["email"]
            fields["assignment_status"] = "manually_assigned"

        assignment_status = fields.get("assignment_status")

        if assignment_status:
            if assignment_status == "accepted":
                if "owner" in fields and "assigned_to_user_id" not in fields:
                    raise HTTPException(
                        400,
                        "Do not provide an owner when accepting a suggestion"
                    )

                if not task["suggested_owner"]:
                    raise HTTPException(
                        400, "No suggested owner is available"
                    )

                if "assigned_to_user_id" not in fields:
                    fields["owner"] = task["suggested_owner"]

            elif assignment_status == "manually_assigned":
                if not fields.get("owner"):
                    raise HTTPException(
                        400, "Provide an owner for manual assignment"
                    )

            elif assignment_status == "unassigned":
                fields["owner"] = "Unassigned"
                fields["assigned_to_user_id"] = None

            else:
                raise HTTPException(
                    400,
                    "assignment_status must be accepted, "
                    "manually_assigned or unassigned"
                )

        elif "owner" in fields:
            fields["assignment_status"] = (
                "unassigned"
                if fields["owner"] == "Unassigned"
                else "manually_assigned"
            )

        if not fields:
            raise HTTPException(400, "Nothing to update")

        if (
            "status" in fields
            and fields.get("approval", task["approval"]) != "approved"
        ):
            raise HTTPException(
                409, "Approve the task before changing its status"
            )

        sets = ", ".join(f"{key}=?" for key in fields)

        conn.execute(
            f"""
            UPDATE tasks
            SET {sets}
            WHERE id=?
            """,
            (*fields.values(), task_id)
        )

        updated = conn.execute(
            "SELECT * FROM tasks WHERE id=?",
            (task_id,)
        ).fetchone()

        result = TaskOut(**dict(updated))

        # Prepare notifications only for actual changes.
        if (
            fields.get("approval") == "approved"
            and old_approval != "approved"
        ):
            notifications_to_send.append((
                "Task approved in MeetFlow",
                f"""Hello,

A task from your meeting "{task['meeting_title']}" has been approved.

Task: {task['description']}
Owner: {result.owner}

Log in to MeetFlow to view the task."""
            ))

        if (
            "owner" in fields
            and result.owner != old_owner
            and result.owner != "Unassigned"
        ):
            notifications_to_send.append((
                "Task reassigned in MeetFlow",
                f"""Hello,

A task from your meeting "{task['meeting_title']}" has been reassigned.

Task: {task['description']}
New owner: {result.owner}

Log in to MeetFlow to view the task."""
            ))

        creator_email = task["creator_email"]

    for subject, message in notifications_to_send:
        send_email(creator_email, subject, message)

    return result



@app.delete("/api/tasks/{task_id}")
def delete_task(
    task_id: int,
    current_user: dict = Depends(get_current_user)
):
    with get_conn() as conn:
        result = conn.execute(
            """
            DELETE FROM tasks
            WHERE id=?
              AND meeting_id IN (
                  SELECT id FROM meetings WHERE user_id=?
              )
            """,
            (task_id, current_user["id"])
        )

        if result.rowcount == 0:
            raise HTTPException(404, "Task not found")

    return {"ok": True}



# ---------------- TASK COMMENTS ----------------

@app.post(
    "/api/tasks/{task_id}/comments",
    response_model=TaskCommentOut
)
def add_task_comment(
    task_id: int,
    body: TaskCommentCreate,
    current_user: dict = Depends(get_current_user)
):
    user_id = current_user["id"]

    with get_conn() as conn:
        task = conn.execute(
            """
            SELECT tasks.id FROM tasks
JOIN meetings ON meetings.id = tasks.meeting_id
WHERE tasks.id=? AND meetings.user_id=?
            """,
            (task_id, user_id)
        ).fetchone()

        if not task:
            raise HTTPException(404, "Task not found")

        cur = conn.execute(
            """
            INSERT INTO task_comments (task_id, user_id, comment)
            VALUES (?, ?, ?)
            """,
            (task_id, user_id, body.comment.strip())
        )

        row = conn.execute(
            """
            SELECT task_comments.*, users.email AS author
            FROM task_comments
            JOIN users ON users.id = task_comments.user_id
            WHERE task_comments.id=?
            """,
            (cur.lastrowid,)
        ).fetchone()

        return TaskCommentOut(**dict(row))


@app.get(
    "/api/tasks/{task_id}/comments",
    response_model=list[TaskCommentOut]
)
def get_task_comments(
    task_id: int,
    current_user: dict = Depends(get_current_user)
):
    user_id = current_user["id"]

    with get_conn() as conn:
        task = conn.execute(
            """
            SELECT tasks.id FROM tasks
JOIN meetings ON meetings.id = tasks.meeting_id
WHERE tasks.id=? AND meetings.user_id=?
            """,
            (task_id, user_id)
        ).fetchone()

        if not task:
            raise HTTPException(404, "Task not found")

        rows = conn.execute(
            """
            SELECT task_comments.*, users.email AS author
            FROM task_comments
            JOIN users ON users.id = task_comments.user_id
            WHERE task_comments.task_id=?
            ORDER BY task_comments.id
            """,
            (task_id,)
        ).fetchall()

        return [TaskCommentOut(**dict(row)) for row in rows]


@app.delete("/api/tasks/{task_id}/comments/{comment_id}")
def delete_task_comment(
    task_id: int,
    comment_id: int,
    current_user: dict = Depends(get_current_user)
):
    user_id = current_user["id"]

    with get_conn() as conn:
        result = conn.execute(
            """
            DELETE FROM task_comments
            WHERE id=?
              AND task_id=?
              AND user_id=?
              AND task_id IN (
                  SELECT tasks.id
                  FROM tasks
                  JOIN meetings ON meetings.id = tasks.meeting_id
                  WHERE meetings.user_id=?
              )
            """,
            (comment_id, task_id, user_id, user_id)
        )

        if result.rowcount == 0:
            raise HTTPException(
                404, "Comment not found or you cannot delete it"
            )

    return {"ok": True}


# ---------------- ADVANCED SEARCH & FILTERS ----------------

@app.get("/api/search/meetings", response_model=list[MeetingOut])
def search_meetings(
    q: str = "",
    current_user: dict = Depends(get_current_user)
):
    user_id = current_user["id"]

    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT id
            FROM meetings
            WHERE user_id=?
              AND (
                  title LIKE ?
                  OR transcript LIKE ?
                  OR summary LIKE ?
              )
            ORDER BY created_at DESC
            """,
            (user_id, f"%{q}%", f"%{q}%", f"%{q}%")
        ).fetchall()

        return [
            _meeting(conn, row["id"], user_id)
            for row in rows
        ]


@app.get("/api/search/tasks", response_model=list[TaskOut])
def search_tasks(
    q: str = "",
    status: str | None = None,
    priority: str | None = None,
    owner: str | None = None,
    approval: str | None = None,
    current_user: dict = Depends(get_current_user)
):
    user_id = current_user["id"]

    query = """
        SELECT tasks.*
        FROM tasks
        JOIN meetings ON meetings.id = tasks.meeting_id
        WHERE meetings.user_id=?
    """

    params = [user_id]

    if q:
        query += " AND tasks.description LIKE ?"
        params.append(f"%{q}%")

    if status:
        query += " AND tasks.status=?"
        params.append(status)

    if priority:
        query += " AND tasks.priority=?"
        params.append(priority)

    if owner:
        query += " AND tasks.owner LIKE ?"
        params.append(f"%{owner}%")

    if approval:
        query += " AND tasks.approval=?"
        params.append(approval)

    query += " ORDER BY tasks.created_at DESC"

    with get_conn() as conn:
        rows = conn.execute(query, params).fetchall()
        return [TaskOut(**dict(row)) for row in rows]





# ---------------- ANALYTICS ----------------

@app.get("/api/analytics")
def analytics(current_user: dict = Depends(get_current_user)):
    user_id = current_user["id"]

    with get_conn() as conn:

        def counts(column: str, where: str = "tasks.approval='approved'"):
            rows = conn.execute(
                f"""
                SELECT tasks.{column} AS k, COUNT(*) AS n
                FROM tasks
                JOIN meetings ON meetings.id = tasks.meeting_id
                WHERE meetings.user_id=? AND {where}
                GROUP BY tasks.{column}
                ORDER BY n DESC
                """,
                (user_id,)
            )
            return {r["k"]: r["n"] for r in rows}

        status = counts("status")
        total = sum(status.values())

        overdue = conn.execute(
            """
            SELECT COUNT(*)
            FROM tasks
            JOIN meetings ON meetings.id = tasks.meeting_id
            WHERE meetings.user_id=?
              AND tasks.approval='approved'
              AND tasks.status!='done'
              AND tasks.due_date < date('now', 'localtime')
            """,
            (user_id,)
        ).fetchone()[0]

        meeting_count = conn.execute(
            "SELECT COUNT(*) FROM meetings WHERE user_id=?",
            (user_id,)
        ).fetchone()[0]

        return {
            "meetings": meeting_count,
            "tasks": total,
            "overdue": overdue,
            "completion_rate": (
                round(100 * status.get("done", 0) / total)
                if total else 0
            ),
            "by_status": status,
            "by_priority": counts("priority"),
            "by_owner": counts("owner"),
            "by_approval": counts("approval", "1=1")
        }


# ---------------- FRONTEND ----------------

@app.get("/")
def index():
    return FileResponse(FRONTEND / "index.html")


app.mount("/static", StaticFiles(directory=FRONTEND), name="static")
