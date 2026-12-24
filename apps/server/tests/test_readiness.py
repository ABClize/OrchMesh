import httpx

from orchmesh.config import Settings
from orchmesh.main import create_app


async def test_readiness_tracks_database_without_exposing_details(app, tmp_path):
    # No parent directory, so the test driver cannot open this database.
    offline = create_app(
        Settings(
            _env_file=None,
            database_dsn=f"sqlite+aiosqlite:///{tmp_path}/missing/private.db",
            data_dir=tmp_path,
        )
    )
    try:
        for instance, status in [(app, 200), (offline, 503)]:
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=instance), base_url="http://test"
            ) as client:
                assert (await client.get("/api/health")).status_code == 200
                result = await client.get("/api/ready")
                assert result.status_code == status
                assert "private.db" not in result.text
    finally:
        await offline.state.db.engine.dispose()
