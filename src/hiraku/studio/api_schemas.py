"""Request and configuration schemas for the Studio HTTP API."""

from __future__ import annotations

import base64
import binascii
import os
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class StudioSettings(BaseModel):
    """Runtime configuration read from the environment by ``create_app``."""

    model_config = ConfigDict(extra="forbid")
    project_path: str = ""

    @classmethod
    def from_env(cls) -> StudioSettings:
        return cls(
            project_path=os.environ.get("HIRAKU_STUDIO_PROJECT_PATH", ""),
        )


class ProjectCreate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    path: str = Field(min_length=1, max_length=4096)
    initialize: bool = True
    install_skills: bool = True
    install_mcp: bool = True

    @field_validator("name", mode="before")
    @classmethod
    def strip_name(cls, value: str | None) -> str | None:
        return value.strip() if value else value


class JobCreate(BaseModel):
    command: list[str] = Field(min_length=1)
    executor: str = "local-detached"
    record_id: str | None = None
    directory: str | None = None


class JobUpdate(BaseModel):
    state: str
    result: dict[str, Any] = Field(default_factory=dict)


class SessionCreate(BaseModel):
    agent: str = Field(min_length=1, max_length=100, pattern=r"^[a-z0-9][a-z0-9._-]*$")


class ChatCreate(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    objective: str = Field(min_length=1, max_length=100_000)
    agent: str = Field(min_length=1, max_length=100, pattern=r"^[a-z0-9][a-z0-9._-]*$")

    @field_validator("title", "objective")
    @classmethod
    def require_nonblank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Value cannot be blank")
        return value.strip()


class ChatTitleUpdate(BaseModel):
    title: str = Field(min_length=1, max_length=200)

    @field_validator("title")
    @classmethod
    def require_nonblank_title(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Title cannot be blank")
        return value.strip()


class ChatDraft(BaseModel):
    agent: str = Field(min_length=1, max_length=100, pattern=r"^[a-z0-9][a-z0-9._-]*$")


class SessionConfigOption(BaseModel):
    config_id: str = Field(min_length=1, max_length=200)
    value: str | bool


class ChatAttachmentPart(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["text", "image", "file"]
    text: str | None = Field(default=None, max_length=6_000_000)
    data: str | None = Field(default=None, max_length=7_000_000)
    mime_type: str | None = Field(default=None, max_length=100)

    @model_validator(mode="after")
    def validate_content(self) -> ChatAttachmentPart:
        if self.type == "text" and self.text is not None and self.data is None:
            return self
        allowed = {
            "image": {"image/jpeg", "image/png", "image/gif", "image/webp"},
            "file": {"application/pdf"},
        }
        if self.type not in allowed or self.mime_type not in allowed[self.type]:
            raise ValueError("Unsupported attachment type")
        if self.data is None or self.text is not None:
            raise ValueError("Attachment data is required")
        try:
            decoded = base64.b64decode(self.data, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise ValueError("Attachment data must be base64 encoded") from exc
        if len(decoded) > 5 * 1024 * 1024:
            raise ValueError("Attachments must be 5 MB or smaller")
        return self


class ChatAttachment(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1, max_length=100)
    name: str = Field(min_length=1, max_length=255)
    type: Literal["image", "document", "file"]
    content_type: str | None = Field(default=None, max_length=100)
    content: list[ChatAttachmentPart] = Field(min_length=1, max_length=4)


class ChatStart(BaseModel):
    objective: str = Field(min_length=1, max_length=100_000)
    config_options: list[SessionConfigOption] = Field(
        default_factory=list, max_length=2
    )
    config_id: str | None = Field(default=None, min_length=1, max_length=200)
    value: str | None = Field(default=None, max_length=500)
    attachments: list[ChatAttachment] = Field(default_factory=list, max_length=5)

    @field_validator("objective")
    @classmethod
    def require_nonblank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Value cannot be blank")
        return value.strip()

    @model_validator(mode="after")
    def validate_attachment_size(self) -> ChatStart:
        if _attachment_size(self.attachments) > 10 * 1024 * 1024:
            raise ValueError("Combined attachments must be 10 MB or smaller")
        return self


class ChatPrompt(BaseModel):
    text: str = Field(default="", max_length=100_000)
    client_id: str | None = Field(default=None, max_length=100)
    session_id: str | None = None
    attachments: list[ChatAttachment] = Field(default_factory=list, max_length=5)

    @model_validator(mode="after")
    def require_text_or_attachments(self) -> ChatPrompt:
        if not self.text.strip() and not self.attachments:
            raise ValueError("Message cannot be blank")
        if _attachment_size(self.attachments) > 10 * 1024 * 1024:
            raise ValueError("Combined attachments must be 10 MB or smaller")
        return self


def _attachment_size(attachments: list[ChatAttachment]) -> int:
    return sum(
        len(part.text.encode("utf-8"))
        if part.text is not None
        else len(part.data or "") * 3 // 4
        for attachment in attachments
        for part in attachment.content
    )


class ChatMessageCreate(BaseModel):
    content: str = Field(min_length=1, max_length=100_000)
    delivery_id: str | None = Field(default=None, max_length=100)


class ChildSessionCreate(BaseModel):
    agent: str = Field(min_length=1, max_length=100, pattern=r"^[a-z0-9][a-z0-9._-]*$")
    task: str = Field(min_length=1, max_length=100_000)

    @field_validator("task")
    @classmethod
    def require_nonblank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Task cannot be blank")
        return value.strip()


class SessionUpdate(BaseModel):
    status: Literal[
        "starting",
        "active",
        "cancel_requested",
        "completed",
        "failed",
        "cancelled",
        "interrupted",
    ]
    native_session_id: str | None = None
    worktree_path: str | None = None


class SessionEventCreate(BaseModel):
    kind: str = Field(min_length=1, max_length=100)
    payload: dict[str, Any] = Field(default_factory=dict)
    delivery_id: str | None = Field(default=None, max_length=100)


class SessionPrompt(BaseModel):
    text: str = Field(min_length=1, max_length=100_000)
    client_id: str | None = None


class PermissionDecision(BaseModel):
    decision: str


class PromptCancellation(BaseModel):
    client_id: str = Field(min_length=1, max_length=100)


class ElicitationDecision(BaseModel):
    request_id: str
    action: str
    content: dict[str, str | int | float | bool | list[str]] | None = None
