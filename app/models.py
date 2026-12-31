"""Pydantic request and response schemas for J.A.R.V.I.S."""

from __future__ import annotations

from typing import Any, Literal

from datetime import datetime

from pydantic import BaseModel, Field, field_validator


ProjectStatus = Literal["active", "paused", "completed", "archived"]
TaskStatus = Literal["todo", "in_progress", "blocked", "done"]
PriorityLevel = Literal["low", "medium", "high", "urgent"]
MemoryKind = Literal["fact", "decision", "note", "daily_summary"]


class ProjectCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    description: str = ""
    status: ProjectStatus = "active"
    priority: PriorityLevel = "medium"
    repo_path: str = ""
    goals: str = ""
    deadline: str | None = None
    color: str = "#38bdf8"


class ProjectUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = None
    status: ProjectStatus | None = None
    priority: PriorityLevel | None = None
    repo_path: str | None = None
    goals: str | None = None
    deadline: str | None = None
    color: str | None = None


class TaskCreate(BaseModel):
    project_id: int | None = None
    title: str = Field(..., min_length=1, max_length=240)
    description: str = ""
    status: TaskStatus = "todo"
    priority: PriorityLevel = "medium"
    due_at: str | None = None
    estimated_mins: int = Field(default=30, ge=1, le=2400)
    tags: list[str] = Field(default_factory=list)
    remind_at: str | None = None


class TaskUpdate(BaseModel):
    project_id: int | None = None
    title: str | None = Field(default=None, min_length=1, max_length=240)
    description: str | None = None
    status: TaskStatus | None = None
    priority: PriorityLevel | None = None
    due_at: str | None = None
    estimated_mins: int | None = Field(default=None, ge=1, le=2400)
    tags: list[str] | None = None


class MemoryCreate(BaseModel):
    project_id: int | None = None
    kind: MemoryKind = "note"
    content: str = Field(..., min_length=1, max_length=8000)
    tags: list[str] = Field(default_factory=list)


class ChatRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=8000)
    conversation_id: int | None = None
    project_id: int | None = None
    model: str | None = None


class BrainDumpRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=8000)
    project_id: int | None = None


class SettingsUpdate(BaseModel):
    ollama_base_url: str | None = None
    ollama_model: str | None = None
    ollama_embed_model: str | None = None
    ollama_keep_alive: str | None = None
    ollama_num_ctx: int | None = Field(default=None, ge=256, le=131072)
    persona_prompt: str | None = None
    workspace_root: str | None = None
    voice_enabled: str | None = None
    voice_engine: str | None = None
    voice_name: str | None = None
    voice_pitch: int | None = Field(default=None, ge=-10, le=10)
    voice_rate: int | None = Field(default=None, ge=-10, le=10)
    voice_auto_speak: str | None = None
    permission_level2_mode: Literal["auto", "confirm"] | None = None
    auto_escalate_cloud: Literal["off", "on"] | None = None


def _validate_iso_timestamp(value: str | None) -> str | None:
    """Reject malformed timestamps at the boundary instead of storing unreachable records."""
    if value is None or not str(value).strip():
        return value
    try:
        datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"Invalid ISO timestamp: {value!r}") from exc
    return value


SectionType = Literal["checklist", "notes", "prompts"]


class CustomSectionCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=80)
    icon: str = Field(default="★", max_length=8)
    color: str = "#38bdf8"
    section_type: SectionType = "checklist"
    description: str = ""


class CustomSectionUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    icon: str | None = Field(default=None, max_length=8)
    color: str | None = None
    section_type: SectionType | None = None
    description: str | None = None


class SectionItemCreate(BaseModel):
    title: str = Field(..., min_length=1, max_length=240)
    content: str = ""
    priority: PriorityLevel = "medium"


class SectionItemUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=240)
    content: str | None = None
    is_done: bool | None = None
    priority: PriorityLevel | None = None


class VoiceSpeakRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=4000)
    engine: str | None = None
    pitch: int | None = Field(default=None, ge=-10, le=10)
    rate: int | None = Field(default=None, ge=-10, le=10)
    voice_name: str | None = None


ReminderStatus = Literal["pending", "triggered", "done", "dismissed"]


class ReminderCreate(BaseModel):
    title: str = Field(..., min_length=1, max_length=240)
    remind_at: str | None = None
    task_id: int | None = None
    email_notify: bool = False

    _remind_at_check = field_validator("remind_at")(_validate_iso_timestamp)


class ReminderUpdate(BaseModel):
    status: ReminderStatus | None = None
    remind_at: str | None = None

    _remind_at_check = field_validator("remind_at")(_validate_iso_timestamp)


class EmailSendRequest(BaseModel):
    to: str = Field(..., min_length=3, max_length=200)
    subject: str = Field(..., min_length=1, max_length=240)
    body: str = Field(..., min_length=1, max_length=8000)


class PhoneWebhookMessage(BaseModel):
    channel: Literal["sms", "notification"] = "sms"
    sender: str = ""
    phone_number: str = ""
    app_name: str = ""
    title: str = ""
    body: str = Field(..., min_length=1, max_length=4000)


class PhoneSendRequest(BaseModel):
    channel: Literal["sms", "notification"] = "sms"
    phone_number: str = ""
    title: str = "SARA AGENT"
    body: str = Field(..., min_length=1, max_length=2000)
    ntfy_topic_url: str | None = None


class ScheduledJobCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    command_text: str = Field(..., min_length=1, max_length=2000)
    run_at: str | None = None
    interval_mins: int = Field(default=0, ge=0, le=10080)

    _run_at_check = field_validator("run_at")(_validate_iso_timestamp)


class HabitCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    target_cadence: str = "daily"


class ApprovalDecision(BaseModel):
    note: str = ""


class ToolResult(BaseModel):
    tool_name: str
    ok: bool
    requires_approval: bool = False
    proposal_id: int | None = None
    output: Any = None
