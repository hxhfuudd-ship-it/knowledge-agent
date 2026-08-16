"""Request models for the desktop Agent API."""

from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, Field


class ThreadCreate(BaseModel):
    title: str = Field(default="新对话", min_length=1, max_length=200)
    project_id: Optional[str] = Field(default=None, min_length=1, max_length=200)


class ThreadUpdate(BaseModel):
    title: Optional[str] = Field(default=None, min_length=1, max_length=200)
    archived: Optional[bool] = None


class ProjectOpen(BaseModel):
    root_path: str = Field(min_length=1, max_length=4_096)


class ProjectUpdate(BaseModel):
    display_name: Optional[str] = Field(default=None, min_length=1, max_length=200)
    archived: Optional[bool] = None


class ProjectRelocate(BaseModel):
    root_path: str = Field(min_length=1, max_length=4_096)


class AttachmentCreate(BaseModel):
    id: Optional[str] = Field(default=None, max_length=200)
    name: str = Field(min_length=1, max_length=255)
    size: Optional[int] = Field(default=None, ge=1, le=10 * 1024 * 1024)
    type: Optional[str] = Field(default=None, max_length=200)
    content_base64: str = Field(min_length=1, max_length=14 * 1024 * 1024)


class MessageCreate(BaseModel):
    role: Literal["user"] = "user"
    content: str = Field(min_length=1, max_length=100_000)
    metadata: Dict[str, Any] = Field(default_factory=dict)
    attachments: List[AttachmentCreate] = Field(default_factory=list, max_length=6)


class RunCreate(BaseModel):
    message_id: Optional[str] = None
    input: Optional[str] = Field(default=None, min_length=1, max_length=100_000)
    content: Optional[str] = Field(default=None, min_length=1, max_length=100_000)
    attachments: List[AttachmentCreate] = Field(default_factory=list, max_length=6)
    approved_tools: List[str] = Field(default_factory=list)


class TurnCreate(BaseModel):
    """Canonical v2 input for one user intent.

    A Turn always starts with inline user input.  The legacy Run endpoint keeps
    accepting ``message_id`` for clients that create a Message separately;
    making that distinction explicit prevents v2 callers from accidentally
    creating a second Turn for an existing message.
    """

    input: Optional[str] = Field(default=None, min_length=1, max_length=100_000)
    content: Optional[str] = Field(default=None, min_length=1, max_length=100_000)
    attachments: List[AttachmentCreate] = Field(default_factory=list, max_length=6)
    # Kept as a compatibility hint for existing clients.  Authorization is
    # still decided by the server-side policy and persisted approvals.
    approved_tools: List[str] = Field(default_factory=list)


class ApprovalDecision(BaseModel):
    note: Optional[str] = Field(default=None, max_length=2_000)
    remember: bool = False


class ApprovalResolve(BaseModel):
    """Canonical approval mutation shared by approve and reject decisions."""

    decision: Literal["approved", "rejected"]
    note: Optional[str] = Field(default=None, max_length=2_000)
    remember: bool = False


class ToolReconcile(BaseModel):
    """Operator decision for a Tool effect whose external result is unknown."""

    disposition: Literal["applied", "not_applied", "failed", "cancelled", "unknown"]
    note: Optional[str] = Field(default=None, max_length=2_000)
    receipt: Dict[str, Any] = Field(default_factory=dict)
    reference: Optional[str] = Field(default=None, max_length=4_096)


class PluginInstall(BaseModel):
    source_path: str = Field(min_length=1, max_length=4_096)
