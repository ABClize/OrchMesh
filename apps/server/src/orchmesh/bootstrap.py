"""First-run account and runtime model configuration, under the API instance lock."""

from pydantic import ValidationError
from sqlalchemy import select

from .accounts import UserCreate, create_account, find_user
from .config import Settings
from .models import validate_model
from .storage import Database, User


async def bootstrap(db: Database, settings: Settings) -> None:
    email = settings.bootstrap_admin_email
    password = settings.bootstrap_admin_password.get_secret_value()
    validate_model(settings)
    async with db.sessions() as session:
        user = (
            await find_user(session, email)
            if email
            else await session.scalar(
                select(User).where(User.__table__.c.is_superuser.is_(True))
            )
        )
        if not email and user is None:
            raise ValueError(
                "尚无管理员，请在环境配置中填写 ORCHMESH_BOOTSTRAP_ADMIN_EMAIL "
                "和 ORCHMESH_BOOTSTRAP_ADMIN_PASSWORD（至少 12 位），然后重新启动。"
            )
        if user is None:
            if len(password) < 12:
                raise ValueError("ORCHMESH_BOOTSTRAP_ADMIN_PASSWORD 至少需要 12 位。")
            if await session.scalar(
                select(User).where(User.__table__.c.is_superuser.is_(True))
            ):
                raise ValueError(
                    "An administrator already exists; bootstrap cannot add another"
                )
            try:
                payload = UserCreate(email=email, password=password, is_superuser=True)
            except ValidationError:
                raise ValueError(
                    "请检查 ORCHMESH_BOOTSTRAP_ADMIN_EMAIL 邮箱格式。"
                ) from None
            user = await create_account(session, payload)
        elif not user.is_superuser:
            raise ValueError(
                "Bootstrap email belongs to a regular user; refusing promotion"
            )
