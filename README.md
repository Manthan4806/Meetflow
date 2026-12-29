# MeetFlow – Intelligent Meeting-to-Execution Platform

MeetFlow transforms meeting conversations into actionable work. Upload a meeting transcript or audio recording and let AI extract summaries, decisions, action items, deadlines and task ownership.

The platform provides a collaborative workspace where teams can review, approve, assign and track tasks generated from meetings.

## Features

### Authentication and Security
- User registration and login
- JWT-based authentication
- Protected API endpoints
- User-specific data isolation

### AI Meeting Intelligence
- AI-powered meeting transcript analysis using the Anthropic API
- Rule-based extraction fallback when an API key is unavailable
- Automatic meeting summaries
- Decision and discussion-point extraction
- Risk and deadline identification
- Action-item and task extraction
- Suggested task ownership

### Task Management
- Task approval and rejection
- Accept or manually change AI-suggested assignments
- Assign tasks to workspace members
- Update task status and priority
- Set and update deadlines
- Task comments
- Task search and filtering

### Audio Processing
- Upload meeting audio recordings
- Audio transcription
- Review and edit transcripts before approval
- Generate meeting summaries and tasks from approved transcripts
- Audio playback and deletion

### Team Workspaces
- Create and manage workspaces
- Invite registered users through email
- Token-based invitation acceptance
- Workspace member listing
- Admin and member roles
- Shared meeting and task access
- Workspace-level task assignment

### Analytics and Search
- Task completion statistics
- Overdue task tracking
- Task status and priority breakdown
- Owner and approval statistics
- Meeting history and search

## Technology Stack

| Component | Technology |
|---|---|
| Backend | Python, FastAPI |
| Frontend | HTML, CSS, JavaScript |
| Database | SQLite |
| AI Integration | Anthropic API |
| Authentication | JWT |
| Audio Processing | Whisper transcription |
| Testing | Pytest |
| API Documentation | Swagger / OpenAPI |
| Version Control | Git and GitHub |

## Project Structure

```text
meeting-to-execution/
│
├── backend/
│   └── app/
│       ├── main.py
│       ├── db.py
│       ├── extractor.py
│       ├── schemas.py
│       ├── audio.py
│       └── notifications.py
│
├── frontend/
│   └── index.html
│
├── sample/
│   └── transcript.txt
│
├── tests/
│   ├── test_api.py
│   ├── test_extractor.py
│   └── test_features.py
│
├── requirements.txt
├── README.md
└── .env.example
```

## Installation and Setup

### 1. Clone the repository

```bash
git clone https://github.com/Manthan4806/Meetflow.git
cd Meetflow
```

### 2. Create a virtual environment

**Windows PowerShell:**

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
```

### 3. Install dependencies

```bash
pip install -r requirements.txt
```

### 4. Configure environment variables

Create a `.env` file using `.env.example` as a reference.

Configure the required application settings, including the JWT secret, and optionally configure:

- `ANTHROPIC_API_KEY`
- `SMTP_HOST`
- `SMTP_PORT`
- `SMTP_USER`
- `SMTP_PASSWORD`
- `FROM_EMAIL`

Keep `.env` and all credentials out of version control.

### 5. Start the backend

```powershell
$env:PYTHONPATH = (Get-Location).Path
python -m uvicorn backend.app.main:app --reload
```

Open the application:

http://127.0.0.1:8000

API documentation:

http://127.0.0.1:8000/docs

## Running Tests

Run the complete automated test suite:

```powershell
pytest -v
```

Current test coverage includes:

- Registration and authentication
- Meeting creation and task extraction
- Task approval and status updates
- Audio upload and approval
- Analytics and meeting search
- AI task assignment
- User-data isolation
- Workspace creation and invitations
- Workspace membership and access permissions

## API Overview

| Method | Endpoint | Description |
|---|---|---|
| POST | `/api/register` | Register a user |
| POST | `/api/login` | Authenticate a user |
| GET | `/api/me` | Get current user |
| POST | `/api/meetings` | Create a meeting |
| GET | `/api/meetings` | List and search meetings |
| GET | `/api/meetings/{id}` | Get meeting details |
| DELETE | `/api/meetings/{id}` | Delete a meeting |
| GET | `/api/tasks` | List and filter tasks |
| PATCH | `/api/tasks/{id}` | Update a task |
| DELETE | `/api/tasks/{id}` | Delete a task |
| GET | `/api/analytics` | Retrieve analytics |
| POST | `/api/audio` | Upload audio |
| GET | `/api/audio` | List audio drafts |
| POST | `/api/audio/{id}/approve` | Approve audio transcript |
| DELETE | `/api/audio/{id}` | Reject audio draft |
| POST | `/api/workspaces` | Create workspace |
| GET | `/api/workspaces` | List workspaces |
| GET | `/api/workspaces/{id}/members` | List workspace members |
| POST | `/api/workspaces/{id}/invite` | Invite a workspace member |
| POST | `/api/workspaces/accept-invitation` | Accept workspace invitation |

## Future Improvements

- Calendar integration
- Slack and Jira integrations
- Automated task reminders
- Real-time collaborative updates
- Meeting platform integrations

---

**MeetFlow – From Conversations to Execution.**