import asyncio
import errno
import os
import uuid
from contextlib import aclosing

import httpx
import pytest
from conftest import authenticated

from orchmesh.workspace import MAX_FILE, OpenFileResponse, open_path


async def test_files_auth_download_range_and_user_boundary(app):
    one, two = await authenticated(app), await authenticated(app, "two@example.com")
    async with aclosing(one), aclosing(two):
        uid = uuid.UUID((await one.get("/api/me")).json()["id"])
        root = app.state.manager.settings.data_dir / "users" / str(uid) / "work"
        root.mkdir(parents=True, exist_ok=True)
        (root / "报告.txt").write_text("hello world")
        listing = await one.get("/api/workspace/entries")
        assert listing.status_code == 200
        assert listing.json()["entries"][0]["name"] == "报告.txt"
        download = await one.get("/api/workspace/file", params={"path": "报告.txt"})
        assert download.content == b"hello world"
        assert "attachment;" in download.headers["content-disposition"]
        partial = await one.get(
            "/api/workspace/file",
            params={"path": "报告.txt"},
            headers={"Range": "bytes=0-4"},
        )
        assert partial.status_code == 206
        assert partial.content == b"hello"
        assert (
            await two.get("/api/workspace/file", params={"path": "报告.txt"})
        ).status_code == 404
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as anon:
            assert (await anon.get("/api/workspace/entries")).status_code == 401


@pytest.mark.parametrize(
    "path", ["../config/models.json", "/etc/passwd", "a/../../secret", "a\\b", "a\x00b"]
)
async def test_invalid_paths(app, path):
    client = await authenticated(app)
    async with aclosing(client):
        assert (
            await client.get("/api/workspace/file", params={"path": path})
        ).status_code == 400


async def test_links_special_files_and_large_files_are_not_served(app, tmp_path):
    client = await authenticated(app)
    async with aclosing(client):
        uid = uuid.UUID((await client.get("/api/me")).json()["id"])
        root = app.state.manager.settings.data_dir / "users" / str(uid) / "work"
        root.mkdir(parents=True, exist_ok=True)
        secret = tmp_path / "outside"
        secret.write_text("secret")
        (root / "link").symlink_to(secret)
        (root / "folder").symlink_to(tmp_path, target_is_directory=True)
        os.mkfifo(root / "pipe")
        os.link(secret, root / "hardlink")
        for name in ("link", "folder/outside", "pipe", "hardlink"):
            assert (
                await client.get("/api/workspace/file", params={"path": name})
            ).status_code == 404
        with (root / "large").open("wb") as f:
            f.truncate(MAX_FILE + 1)
        assert (
            await client.get("/api/workspace/file", params={"path": "large"})
        ).status_code == 413


def test_open_descriptor_survives_path_replacement(tmp_path):
    root = tmp_path / "work"
    root.mkdir()
    file = root / "file"
    file.write_bytes(b"allowed")
    outside = tmp_path / "secret"
    outside.write_bytes(b"secret")
    fd = open_path(root, "file")
    try:
        file.unlink()
        file.symlink_to(outside)
        assert os.read(fd, 100) == b"allowed"
    finally:
        os.close(fd)


@pytest.fixture
def pinned_download(tmp_path):
    path = tmp_path / "report.txt"
    path.write_bytes(b"allowed")
    fd = open_path(tmp_path, path.name)
    yield OpenFileResponse(fd, stat_result=os.fstat(fd), filename=path.name)
    with pytest.raises(OSError) as error:
        os.fstat(fd)
    assert error.value.errno == errno.EBADF


def download_scope(method="GET", byte_range=None):
    return {
        "type": "http",
        "method": method,
        "asgi": {"spec_version": "2.4"},
        "headers": [(b"range", byte_range)] if byte_range else [],
        "extensions": {"http.response.pathsend": {}},
    }


async def receive():
    raise AssertionError("ASGI 2.4 uses send to signal disconnects")


async def test_download_keeps_authorized_file_when_pathsend_is_offered(
    tmp_path, pinned_download
):
    scope = download_scope()
    messages = []

    async def send(message):
        if message["type"] == "http.response.start":
            path = tmp_path / "report.txt"
            path.unlink()
            path.write_bytes(b"replacement")
        messages.append(message)

    await pinned_download(scope, receive, send)
    assert messages[0]["status"] == 200
    assert messages[1:] == [
        {"type": "http.response.body", "body": b"allowed", "more_body": False}
    ]
    assert "http.response.pathsend" in scope["extensions"]


@pytest.mark.parametrize(
    "method,byte_range,status",
    [
        ("GET", b"bytes=0-1,5-6", 206),
        ("GET", b"bytes=7-", 416),
        ("HEAD", None, 200),
        ("HEAD", b"bytes=1-3", 206),
    ],
)
async def test_download_ranges_and_header_only_responses(
    pinned_download, method, byte_range, status
):
    messages = []

    async def send(message):
        messages.append(message)

    await pinned_download(download_scope(method, byte_range), receive, send)
    assert messages[0]["status"] == status
    headers = dict(messages[0]["headers"])
    body = b"".join(m["body"] for m in messages[1:])
    if method == "HEAD":
        assert not body
        assert headers[b"content-length"] == (b"3" if byte_range else b"7")
    elif status == 416:
        assert headers[b"content-range"] == b"bytes */7"
    else:
        assert headers[b"content-type"].startswith(b"multipart/byteranges;")
        assert int(headers[b"content-length"]) == len(body)
        assert b"bytes 0-1/7\r\n\r\nal\r\n" in body
        assert b"bytes 5-6/7\r\n\r\ned\r\n" in body


@pytest.mark.parametrize("error", [BrokenPipeError, asyncio.CancelledError])
async def test_interrupted_download_closes_descriptor(pinned_download, error):
    async def send(message):
        if message["type"] == "http.response.body":
            raise error

    with pytest.raises(error):
        await pinned_download(download_scope(), receive, send)
