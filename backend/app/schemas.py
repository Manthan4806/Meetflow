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


class MeetingOut(BaseModel):
    id: int
    title: str
    summary: str
    decisions: list[str]
    tasks: list[TaskOut]
    transcript: str
    created_at: str
    has_audio: bool = False
