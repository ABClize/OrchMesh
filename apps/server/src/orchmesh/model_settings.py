"""Administrator-only model settings. Public composer catalog stays secret-free."""

import asyncio
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import SecretStr
from sqlalchemy import select

from .config import ModelProfile
from .config_report import overview, proxy_summary
from .model_registry import model_transaction, write_catalog
from .models import probe_model, validate_profile
from .providers import PRESETS, vendor
from .search_settings import SearchConfig, load_search, save_search
from .storage import ACTIVE, Task, User


class ModelWrite(ModelProfile):
    api_key: SecretStr = SecretStr("")
    revision: str = "environment"
    make_default: bool = False
    creating: bool = False


def router(settings, auth, db):
    api = APIRouter(prefix="/api/settings", tags=["model-settings"])
    probes = asyncio.Semaphore(2)

    async def administrator(user: Annotated[User, Depends(auth.current_user)]):
        if not user.is_superuser:
            raise HTTPException(403, "仅管理员可以管理模型。")
        return user

    proxy = proxy_summary(settings)

    def public(profile):
        return {
            **profile.model_dump(mode="json", exclude={"api_key"}),
            "has_key": bool(profile.api_key.get_secret_value()),
            "supported_efforts": profile.effort_ids,
            "resolved_provider": vendor(profile),
        }

    def candidate(body, models):
        previous = next((p for p in models if p.key == body.key), None)
        key = body.api_key
        if not key.get_secret_value() and previous:
            key = previous.api_key
        # Blank means retaining a secret, not sending it to a newly edited host.
        if (
            previous
            and not body.api_key.get_secret_value()
            and (body.base_url, body.api, body.provider)
            != (previous.base_url, previous.api, previous.provider)
        ):
            raise HTTPException(422, "修改接口地址、协议或厂商时请重新填写密钥。")
        profile = ModelProfile.model_validate(
            {
                **body.model_dump(exclude={"revision", "make_default", "creating"}),
                "api_key": key,
                "supported_efforts": [],
            }
        )

        try:
            validate_profile(profile)
        except ValueError as error:
            raise HTTPException(422, str(error)) from None
        return profile

    @api.get("/models")
    async def list_models(user: Annotated[User, Depends(administrator)]) -> dict:
        models, default, revision = settings.model_catalog()
        return {
            "models": [public(p) for p in models],
            "default": default,
            "revision": revision,
            "providers": PRESETS,
            "runtime": overview(settings, models, default, revision, proxy),
            "search": load_search(settings).public(),
        }

    @api.put("/search")
    async def update_search(
        body: SearchConfig, user: Annotated[User, Depends(administrator)]
    ) -> dict:
        async with model_transaction(settings, db, editing=True):
            current = load_search(settings)
            if current.revision != body.revision:
                raise HTTPException(409, "搜索配置已更新，请刷新后重新编辑。")
            try:
                save_search(settings, body, current)
            except ValueError as error:
                raise HTTPException(422, str(error)) from None
            return body.public()

    @api.post("/models/probe")
    async def probe(
        body: ModelWrite,
        user: Annotated[User, Depends(administrator)],
        test: bool = False,
    ) -> dict:
        profile = candidate(body, settings.model_catalog()[0])
        try:
            async with probes:
                return await probe_model(settings, profile, test=test)
        except ValueError as error:
            raise HTTPException(422, str(error)) from None

    @api.put("/models")
    async def save(
        body: ModelWrite, user: Annotated[User, Depends(administrator)]
    ) -> dict:
        # Wait for probe capacity before excluding admissions. Saving only
        # inspects the local model profile, never sends a test prompt.
        async with probes, model_transaction(settings, db, editing=True) as session:
            models, default, revision = settings.model_catalog()
            if revision != body.revision:
                raise HTTPException(409, "配置已被更新，请刷新设置后重新编辑。")
            if body.creating and any(p.key == body.key for p in models):
                raise HTTPException(409, "模型标识已存在，请使用其他标识。")
            profile = candidate(body, models)
            try:
                info = await probe_model(settings, profile)
            except ValueError as error:
                raise HTTPException(422, str(error)) from None
            profile.supported_efforts = [e["id"] for e in info["efforts"]]
            active = await session.scalars(select(Task).where(Task.status.in_(ACTIVE)))
            if any(
                t.model.get("key", "default") == profile.key
                or (body.make_default and "key" not in t.model)
                for t in active
                if not t.workflow_version_id or t.model
            ):
                raise HTTPException(
                    409, "该模型仍有运行或等待中的任务，请结束后再编辑。"
                )
            models = [profile if p.key == profile.key else p for p in models]
            if not any(p.key == profile.key for p in models):
                models.append(profile)
            if body.make_default or not default:
                default = profile.key
            write_catalog(settings, models, default, str(uuid.uuid4()))
            return {"model": public(profile), "efforts": info["efforts"]}

    return api
