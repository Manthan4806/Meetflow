
import json
import sqlite3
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
from .schemas import MeetingIn, MeetingOut, TaskOut, TaskUpdate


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


# ---------------- MEETING HELPERS ----------------

def _meeting(conn, meeting_id: int, user_id: int) -> MeetingOut:
    m = conn.execute(
        "SELECT * FROM meetings WHERE id=? AND user_id=?",
        (meeting_id, user_id)
    ).fetchone()

    if not m:
        raise HTTPException(404, "Meeting not found")

    tasks = conn.execute(
        "SELECT * FROM tasks WHERE meeting_id=? ORDER BY id",
        (meeting_id,)
    ).fetchall()

    return MeetingOut(
        id=m["id"],
        title=m["title"],
        summary=m["summary"],
        decisions=json.loads(m["decisions"]),
        tasks=[TaskOut(**dict(t)) for t in tasks],
        transcript=m["transcript"],
        created_at=m["created_at"],
        has_audio=bool(m["audio_file"]),
    )


def _insert_meeting(
    conn,
    user_id: int,
    title: str,
    transcript: str,
    result: dict,
    audio_file: str | None = None
) -> MeetingOut:

    cur = conn.execute(
        """INSERT INTO meetings
           (user_id, title, transcript, summary, decisions, audio_file)
           VALUES (?, ?, ?, ?, ?, ?)""",
        (
            user_id,
            title,
            transcript,
            result.get("summary", ""),
            json.dumps(result.get("decisions", [])),
            audio_file
        )
    )

    mid = cur.lastrowid

    for t in result.get("tasks", []):
        conn.execute(
            """INSERT INTO tasks
               (meeting_id, description, owner, due_date, priority, approval)
               VALUES (?, ?, ?, ?, ?, 'pending')""",
            (
                mid,
                t["description"],
                t.get("owner") or "Unassigned",
                t.get("due_date"),
                t.get("priority", "medium")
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
        return _insert_meeting(
            conn,
            current_user["id"],
            body.title,
            body.transcript,
            result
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
                COALESCE(SUM(t.approval='approved' AND t.status='done'), 0) AS done
            FROM meetings m
            LEFT JOIN tasks t ON t.meeting_id = m.id
            WHERE m.user_id=?
              AND (
                  instr(lower(m.title || ' ' || m.transcript), lower(?)) > 0
                  OR ? = ''
              )
            GROUP BY m.id
            ORDER BY m.id DESC
            """,
            (current_user["id"], q, q)
        ).fetchall()

        return [dict(r) for r in rows]


@app.get("/api/meetings/{meeting_id}", response_model=MeetingOut)
def get_meeting(
    meeting_id: int,
    current_user: dict = Depends(get_current_user)
):
    with get_conn() as conn:
        return _meeting(conn, meeting_id, current_user["id"])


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
    # Only these internal table names are permitted.
    if table not in {"meetings", "audio_drafts"}:
        raise HTTPException(400, "Invalid audio source")

    with get_conn() as conn:
        row = conn.execute(
            f"SELECT audio_file FROM {table} WHERE id=? AND user_id=?",
            (row_id, user_id)
        ).fetchone()

    if (
        not row
        or not row["audio_file"]
        or not (audio.upload_dir() / row["audio_file"]).exists()
    ):
        raise HTTPException(404, "Audio not found")

    return FileResponse(audio.upload_dir() / row["audio_file"])


@app.get("/api/meetings/{meeting_id}/audio")
def meeting_audio(
    meeting_id: int,
    current_user: dict = Depends(get_current_user)
):
    return _audio_response("meetings", meeting_id, current_user["id"])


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
            row["audio_file"]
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
        WHERE meetings.user_id=?
    """
    args = [current_user["id"]]

    if approval:
        query += " AND tasks.approval=?"
        args.append(approval)

    if status:
        query += " AND tasks.status=?"
        args.append(status)

    if owner:
        query += " AND tasks.owner=?"
        args.append(owner)

    query += " ORDER BY tasks.due_date IS NULL, tasks.due_date, tasks.id"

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
            raise HTTPException(400, f"{key} must be one of {sorted(allowed)}")

    if not fields:
        raise HTTPException(400, "Nothing to update")

    user_id = current_user["id"]

    with get_conn() as conn:
        task = conn.execute(
            """
            SELECT tasks.approval
            FROM tasks
            JOIN meetings ON meetings.id = tasks.meeting_id
            WHERE tasks.id=? AND meetings.user_id=?
            """,
            (task_id, user_id)
        ).fetchone()

        if not task:
            raise HTTPException(404, "Task not found")

        if (
            "status" in fields
            and fields.get("approval", task["approval"]) != "approved"
        ):
            raise HTTPException(
                409,
                "Approve the task before changing its status"
            )

        sets = ", ".join(f"{key}=?" for key in fields)

        conn.execute(
            f"""
            UPDATE tasks
            SET {sets}
            WHERE id=?
              AND meeting_id IN (
                  SELECT id FROM meetings WHERE user_id=?
              )
            """,
            (*fields.values(), task_id, user_id)
        )

        updated = conn.execute(
            "SELECT * FROM tasks WHERE id=?",
            (task_id,)
        ).fetchone()

        return TaskOut(**dict(updated))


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
