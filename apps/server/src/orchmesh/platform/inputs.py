"""Immutable task inputs: FastAPI uploads and existing artifact authorization."""

import asyncio
import hashlib
import uuid
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, UploadFile
from pydantic import BaseModel
from sqlalchemy import select

from ..storage import Artifact, Conversation, Task, User
from ..workspace import MAX_FILE
from .sharing import conversation_files
from .views import file_summary
from .workfiles import install_blob, workspace_path


class ConversationFile(BaseModel):
    id: str
    name: str
    size: int
    path: str
    source: Literal["upload", "delivery"]
    created_at: str

    @classmethod
    def from_artifact(cls, row: Artifact) -> "ConversationFile":
        return cls(
            **file_summary(row),
            source="upload" if row.task_id == "input" else "delivery",
            created_at=row.created_at,
        )


def router(auth, db, settings):
    api = APIRouter(prefix="/api/conversations", tags=["platform"])

    async def owned(session, identifier, user):
        row = await session.scalar(
            select(Conversation)
            .where(Conversation.id == identifier, Conversation.user_id == user.id)
            .with_for_update()
        )
        if row is None:
            raise HTTPException(404, "Conversation not found")
        return row

    @api.get("/{conversation_id}/inputs")
    async def listing(
        conversation_id: str,
        user: Annotated[User, Depends(auth.current_user)],
        delegable: bool = False,
    ) -> list[ConversationFile]:
        async with db.sessions() as session:
            conversation = await owned(session, conversation_id, user)
            if delegable:
                if conversation.legacy or conversation.archived:
                    return []
                rows = await conversation_files(session, conversation)
            else:
                rows = (
                    await session.scalars(
                        select(Artifact).where(
                            Artifact.owner_id == user.id,
                            Artifact.conversation_id == conversation_id,
                            Artifact.task_id == "input",
                        )
                    )
                ).all()
        # Display order is independent of the stable grant order used at admission.
        return [
            ConversationFile.from_artifact(row)
            for row in sorted(
                rows, key=lambda row: (row.created_at, row.id), reverse=True
            )
        ]

    @api.post("/{conversation_id}/inputs", status_code=201)
    async def upload(
        conversation_id: str,
        file: UploadFile,
        user: Annotated[User, Depends(auth.current_user)],
    ) -> dict:
        data = await file.read(MAX_FILE + 1)
        if len(data) > MAX_FILE:
            raise HTTPException(413, "Input exceeds 20 MiB")
        name = Path((file.filename or "input").replace("\\", "/")).name
        # Every subsequent task stages the authorized inputs. Reject names
        # the guest or local filesystem could never open before registering one.
        try:
            name = workspace_path(name)
        except ValueError:
            raise HTTPException(
                422, "文件名无效或超过 255 字节，请改名后上传。"
            ) from None
        async with db.sessions.begin() as session:
            conversation = await owned(session, conversation_id, user)
            if conversation.legacy or conversation.archived:
                raise HTTPException(409, "Conversation is read-only")
            if await session.scalar(
                select(Task.id).where(
                    Task.conversation_id == conversation_id,
                    Task.foreground,
                    Task.outcome.is_(None),
                )
            ):
                raise HTTPException(409, "Upload before starting a task")
            identifier = str(uuid.uuid4())
            directory = settings.data_dir / "inputs" / identifier
            path = directory / name
            await asyncio.to_thread(install_blob, path, data)
            session.add(
                Artifact(
                    id=identifier,
                    owner_id=user.id,
                    task_id="input",
                    conversation_id=conversation_id,
                    name=name,
                    path=str(path),
                    digest=hashlib.sha256(data).hexdigest(),
                    size=len(data),
                )
            )
        return {"id": identifier, "name": name}

    return api
