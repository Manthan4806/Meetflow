
from typing import Optional
from pydantic import BaseModel, Field


class MeetingIn(BaseModel):
    title: str = Field(min_length=1)
    transcript: str = Field(min_length=1)


class TaskOut(BaseModel):
    id: int
    meeting_id: int
    description: str
    owner: str
    suggested_owner: Optional[str] = None
    assignment_reason: Optional[str] = None
    assignment_status: str = "unassigned"
    due_date: Optional[str] = None
    priority: str
    status: str
    approval: str


class TaskUpdate(BaseModel):
    description: Optional[str] = Field(default=None, min_length=1)
    approval: Optional[str] = None
    status: Optional[str] = None
    owner: Optional[str] = None
    due_date: Optional[str] = None
    priority: Optional[str] = None
    assignment_status: Optional[str] = None


class MeetingOut(BaseModel):
    id: int
    title: str
    summary: str
    discussion_points: list[str] = Field(default_factory=list)
    decisions: list[str]
    risks: list[str] = Field(default_factory=list)
    deadlines: list[str] = Field(default_factory=list)
    tasks: list[TaskOut]
    transcript: str
    created_at: str
    has_audio: bool = False


class TaskCommentCreate(BaseModel):
    comment: str = Field(min_length=1, max_length=2000)


class TaskCommentOut(BaseModel):
    id: int
    task_id: int
    user_id: int
    author: str
    comment: str
    created_at: str
