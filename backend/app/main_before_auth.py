import json
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

load_dotenv()

from . import audio  # noqa: E402
from .db import get_conn, init_db  # noqa: E402
from .extractor import extract  # noqa: E402
from .schemas import MeetingIn, MeetingOut, TaskOut, TaskUpdate  # noqa: E402

VALID_STATUS = {"todo", "in_progress", "done"}
VALID_APPROVAL = {"pending", "approved", "rejected"}
VALID_PRIORITY = {"low", "medium", "high"}
FRONTEND = Path(__file__).resolve().parents[2] / "frontend"

app = FastAPI(title="Meeting-to-Execution Platform")


@app.on_event("startup")
def _startup():
    init_db()


def _meeting(conn, meeting_id: int) -> MeetingOut:
    m = conn.execute("SELECT * FROM meetings WHERE id=?", (meeting_id,)).fetchone()
    if not m:
        raise HTTPException(404, "Meeting not found")
    tasks = conn.execute("SELECT * FROM tasks WHERE meeting_id=? ORDER BY id", (meeting_id,)).fetchall()
    return MeetingOut(
        id=m["id"], title=m["title"], summary=m["summary"],
        decisions=json.loads(m["decisions"]), tasks=[TaskOut(**dict(t)) for t in tasks],
        transcript=m["transcript"], created_at=m["created_at"], has_audio=bool(m["audio_file"]),
    )


def _insert_meeting(conn, title: str, transcript: str, result: dict, audio_file: str | None = None) -> MeetingOut:
    cur = conn.execute(
        "INSERT INTO meetings(title, transcript, summary, decisions, audio_file) VALUES (?,?,?,?,?)",
        (title, transcript, result.get("summary", ""), json.dumps(result.get("decisions", [])), audio_file),
    )
    mid = cur.lastrowid
    for t in result.get("tasks", []):
        conn.execute(
            "INSERT INTO tasks(meeting_id, description, owner, due_date, priority, approval) VALUES (?,?,?,?,?,'pending')",
            (mid, t["description"], t.get("owner") or "Unassigned", t.get("due_date"), t.get("priority", "medium")),
        )
    return _meeting(conn, mid)


@app.post("/api/meetings", response_model=MeetingOut)
def create_meeting(body: MeetingIn):
    result = extract(body.transcript)
    with get_conn() as conn:
        return _insert_meeting(conn, body.title, body.transcript, result)


@app.get("/api/meetings")
def list_meetings(q: str = ""):
    with get_conn() as conn:
        rows = conn.execute(
            """SELECT m.id, m.title, m.created_at, m.audio_file IS NOT NULL AS has_audio,
                      COUNT(t.id) AS tasks,
                      COALESCE(SUM(t.approval='pending'), 0) AS pending,
                      COALESCE(SUM(t.approval='approved' AND t.status='done'), 0) AS done
               FROM meetings m LEFT JOIN tasks t ON t.meeting_id = m.id
               WHERE instr(lower(m.title || ' ' || m.transcript), lower(?)) > 0 OR ? = ''
               GROUP BY m.id ORDER BY m.id DESC""",
            (q, q),
        ).fetchall()
        return [dict(r) for r in rows]


@app.delete("/api/meetings/{meeting_id}")
def delete_meeting(meeting_id: int):
    with get_conn() as conn:
        row = conn.execute("SELECT audio_file FROM meetings WHERE id=?", (meeting_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Meeting not found")
        conn.execute("DELETE FROM meetings WHERE id=?", (meeting_id,))
    audio.remove(row["audio_file"])
    return {"ok": True}


def _audio_response(table: str, row_id: int) -> FileResponse:
    with get_conn() as conn:
        row = conn.execute(f"SELECT audio_file FROM {table} WHERE id=?", (row_id,)).fetchone()
    if not row or not row["audio_file"] or not (audio.upload_dir() / row["audio_file"]).exists():
        raise HTTPException(404, "Audio not found")
    return FileResponse(audio.upload_dir() / row["audio_file"])


@app.get("/api/meetings/{meeting_id}/audio")
def meeting_audio(meeting_id: int):
    return _audio_response("meetings", meeting_id)


@app.post("/api/audio")
def upload_audio(title: str = Form(min_length=1), file: UploadFile = File()):
    """Transcribe a recording and hold it as a draft until someone approves it."""
    try:
        name = audio.save(file.file, file.filename)
    except ValueError as e:
        raise HTTPException(400, str(e))
    try:
        text = audio.transcribe(name)
    except ImportError:
        audio.remove(name)
        raise HTTPException(503, "Transcription needs faster-whisper: pip install -r requirements.txt")
    except Exception as e:
        audio.remove(name)
        raise HTTPException(422, f"Could not transcribe this file: {e}")
    if not text:
        audio.remove(name)
        raise HTTPException(422, "No speech detected")
    with get_conn() as conn:
        cur = conn.execute("INSERT INTO audio_drafts(title, transcript, audio_file) VALUES (?,?,?)", (title, text, name))
        return {"id": cur.lastrowid, "title": title, "transcript": text}


@app.get("/api/audio")
def list_drafts():
    with get_conn() as conn:
        rows = conn.execute("SELECT id, title, transcript, created_at FROM audio_drafts ORDER BY id DESC")
        return [dict(r) for r in rows]


@app.get("/api/audio/{draft_id}/file")
def draft_audio(draft_id: int):
    return _audio_response("audio_drafts", draft_id)


@app.post("/api/audio/{draft_id}/approve", response_model=MeetingOut)
def approve_draft(draft_id: int, body: MeetingIn):
    with get_conn() as conn:
        row = conn.execute("SELECT audio_file FROM audio_drafts WHERE id=?", (draft_id,)).fetchone()
    if not row:
        raise HTTPException(404, "Draft not found")
    result = extract(body.transcript)  # outside the write transaction: may be slow
    with get_conn() as conn:
        if conn.execute("DELETE FROM audio_drafts WHERE id=?", (draft_id,)).rowcount == 0:
            raise HTTPException(409, "Draft was already approved or rejected")
        return _insert_meeting(conn, body.title, body.transcript, result, row["audio_file"])


@app.delete("/api/audio/{draft_id}")
def reject_draft(draft_id: int):
    with get_conn() as conn:
        row = conn.execute("SELECT audio_file FROM audio_drafts WHERE id=?", (draft_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Draft not found")
        conn.execute("DELETE FROM audio_drafts WHERE id=?", (draft_id,))
    audio.remove(row["audio_file"])
    return {"ok": True}


@app.get("/api/meetings/{meeting_id}", response_model=MeetingOut)
def get_meeting(meeting_id: int):
    with get_conn() as conn:
        return _meeting(conn, meeting_id)


@app.get("/api/tasks", response_model=list[TaskOut])
def list_tasks(status: str | None = None, owner: str | None = None, approval: str | None = "approved"):
    q, args = "SELECT * FROM tasks WHERE 1=1", []
    if approval:
        q += " AND approval=?"; args.append(approval)
    if status:
        q += " AND status=?"; args.append(status)
    if owner:
        q += " AND owner=?"; args.append(owner)
    with get_conn() as conn:
        return [TaskOut(**dict(r)) for r in conn.execute(q + " ORDER BY due_date IS NULL, due_date, id", args)]


@app.patch("/api/tasks/{task_id}", response_model=TaskOut)
def update_task(task_id: int, body: TaskUpdate):
    # exclude_unset (not exclude_none) so that a due date can be cleared.
    fields = {k: v for k, v in body.model_dump(exclude_unset=True).items() if v is not None or k == "due_date"}
    for key, allowed in (("status", VALID_STATUS), ("approval", VALID_APPROVAL), ("priority", VALID_PRIORITY)):
        if key in fields and fields[key] not in allowed:
            raise HTTPException(400, f"{key} must be one of {sorted(allowed)}")
    if not fields:
        raise HTTPException(400, "Nothing to update")
    with get_conn() as conn:
        task = conn.execute("SELECT approval FROM tasks WHERE id=?", (task_id,)).fetchone()
        if not task:
            raise HTTPException(404, "Task not found")
        if "status" in fields and fields.get("approval", task["approval"]) != "approved":
            raise HTTPException(409, "Approve the task before changing its status")
        sets = ", ".join(f"{k}=?" for k in fields)
        conn.execute(f"UPDATE tasks SET {sets} WHERE id=?", (*fields.values(), task_id))
        return TaskOut(**dict(conn.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()))


@app.delete("/api/tasks/{task_id}")
def delete_task(task_id: int):
    with get_conn() as conn:
        conn.execute("DELETE FROM tasks WHERE id=?", (task_id,))
    return {"ok": True}


@app.get("/api/analytics")
def analytics():
    with get_conn() as conn:
        def counts(column: str, where: str = "approval='approved'") -> dict:
            rows = conn.execute(f"SELECT {column} AS k, COUNT(*) AS n FROM tasks WHERE {where} GROUP BY k ORDER BY n DESC")
            return {r["k"]: r["n"] for r in rows}

        status = counts("status")
        total = sum(status.values())
        overdue = conn.execute(
            "SELECT COUNT(*) FROM tasks WHERE approval='approved' AND status!='done' "
            "AND due_date < date('now', 'localtime')"
        ).fetchone()[0]
        return {
            "meetings": conn.execute("SELECT COUNT(*) FROM meetings").fetchone()[0],
            "tasks": total,
            "overdue": overdue,
            "completion_rate": round(100 * status.get("done", 0) / total) if total else 0,
            "by_status": status,
            "by_priority": counts("priority"),
            "by_owner": counts("owner"),
            "by_approval": counts("approval", "1=1"),
        }


@app.get("/")
def index():
    return FileResponse(FRONTEND / "index.html")


app.mount("/static", StaticFiles(directory=FRONTEND), name="static")
