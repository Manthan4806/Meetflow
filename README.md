# Intelligent Meeting-to-Execution Platform

Paste a meeting transcript → get a summary, decisions and an owner-assigned, dated task board.

## Features
- AI extraction of summary, decisions, action items (owner, due date, priority) via the Anthropic API
- Offline rule-based fallback (no API key needed)
- Task approval: extracted tasks stay pending until you edit/approve or reject them
- Audio approval: upload a recording, review the local Whisper transcript, then approve it for extraction
- Meeting history with search, transcript, audio playback and delete
- Analytics dashboard: completion rate, overdue, tasks by status, priority, owner and approval
- Task board with status tracking (todo / in progress / done), filtering, delete
- REST API (FastAPI) + SQLite storage + single-page frontend

## Quick start
```bash
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env        # optionally add ANTHROPIC_API_KEY
uvicorn backend.app.main:app --reload
```
Open http://localhost:8000 and paste `sample/transcript.txt`.
API docs: http://localhost:8000/docs

## Tests
```bash
pytest
```

## Docker
```bash
docker build -t m2e . && docker run -p 8000:8000 --env-file .env m2e
```

## API
| Method | Path | Purpose |
|---|---|---|
| POST | /api/meetings | Submit transcript, returns extracted summary/tasks |
| GET | /api/meetings, /api/meetings/{id} | List / fetch meetings |
| GET | /api/tasks?status=&owner=&approval= | List tasks (approved by default) |
| DELETE | /api/meetings/{id} | Delete meeting, its tasks and audio |
| GET | /api/analytics | Dashboard numbers |
| POST / GET | /api/audio | Upload a recording / list transcripts awaiting approval |
| POST | /api/audio/{id}/approve | Approve (edited) transcript and extract |
| DELETE | /api/audio/{id} | Reject transcript |
| PATCH | /api/tasks/{id} | Update status/owner/due date/priority |
| DELETE | /api/tasks/{id} | Delete task |

## Structure
```
backend/app/   main.py (API), extractor.py (AI + fallback), db.py, schemas.py
frontend/      index.html
sample/        example transcript
tests/         pytest suite
```

## Ideas to extend
Slack/Email/Jira/Google Calendar integrations, reminders for overdue tasks, auth + teams, follow-up detection across meetings.
