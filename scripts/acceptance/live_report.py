"""Opt-in paid report acceptance using reviewed public notes and real gVisor."""

import argparse
import json
import re
import secrets
import tempfile
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlsplit

from bs4 import BeautifulSoup
from harness import api
from live_context import Experiment
from live_meter import emit, meter, usage
from live_reuse import tool_results
from markdown_it import MarkdownIt
from migration import ROOT
from postgres import connect, database, until
from sandbox_recovery import guest

from orchmesh.config import Settings
from orchmesh.models import validate_model
from orchmesh.platform.boxes import image_path

NAMES = {"report.md", "report.html", "sources.json"}


def verify_report(files: dict[str, bytes], sources: dict) -> None:
    """Check structure and provenance. This does not verify factual accuracy."""
    if files.keys() != NAMES:
        raise ValueError("Expected report.md, report.html and sources.json")
    if json.loads(files["sources.json"]) != sources:
        raise ValueError("sources.json differs from the reviewed input")
    expected = {entry["url"] for entry in sources["sources"]}
    for name in ("report.md", "report.html"):
        content = files[name].decode()
        if name.endswith(".md"):
            content = MarkdownIt().render(content)
        doc = BeautifulSoup(content, "html.parser")
        links = {
            a["href"] for a in doc.select("a[href]") if not a["href"].startswith("#")
        }
        if links != expected:
            raise ValueError(f"{name} citations differ from the source list")
        if doc.select_one(
            "script,iframe,object,embed,form,link,base,meta[http-equiv],[src],[srcset]"
        ) or any(key.startswith("on") for tag in doc.find_all() for key in tag.attrs):
            raise ValueError(f"{name} expected static content")
        styles = [s.get_text() for s in doc.select("style")]
        styles.extend(tag["style"] for tag in doc.select("[style]"))
        if any(re.search(r"@import|url\s*\(", css, re.I) for css in styles):
            raise ValueError(f"{name} expected inline styling only")
        text = doc.get_text(" ", strip=True)
        if not doc.h1 or not all(
            label in text for label in ("A2A", "MCP", "事实", "推断", "不确定")
        ):
            raise ValueError(f"{name} is missing a title or section labels")


def check_sources(data: dict) -> None:
    if (
        set(data) != {"checked_at", "sources"}
        or date.fromisoformat(data["checked_at"]).isoformat() != data["checked_at"]
    ):
        raise ValueError("Expected checked_at (YYYY-MM-DD) and sources")
    origins = set()
    urls = set()
    for entry in data["sources"]:
        if set(entry) != {"title", "url", "notes"} or not all(
            isinstance(value, str) and value.strip() for value in entry.values()
        ):
            raise ValueError("Each source needs title, url and notes")
        url = urlsplit(entry["url"])
        if url.scheme != "https" or url.query or url.username or url.password:
            raise ValueError("Expected an official HTTPS URL")
        if (
            url.netloc == "a2a-protocol.org"
            or url.netloc == "github.com"
            and url.path.startswith("/a2aproject/")
        ):
            origins.add("a2a")
        elif (
            url.netloc == "modelcontextprotocol.io"
            or url.netloc == "github.com"
            and url.path.startswith("/modelcontextprotocol/")
        ):
            origins.add("mcp")
        else:
            raise ValueError("Unexpected source URL")
        urls.add(entry["url"])
    if len(origins) != 2 or len(urls) != len(data["sources"]):
        raise ValueError("Use distinct A2A and MCP sources")


def export_report(files: dict[str, bytes], output: Path) -> None:
    if output.resolve().is_relative_to(ROOT):
        raise ValueError("Choose a new folder outside the repository")
    output.mkdir(mode=0o700)
    for name in NAMES:
        with (output / name).open("xb") as stream:
            stream.write(files[name])


ROLES = {
    "协议研究员": "梳理 A2A 和 MCP 各自解决的问题与组合方式，注明依据。",
    "事实核对员": "核对事实和引用，指出不能从资料推出的结论，解释协议边界。",
    "技术撰稿人": "为内部平台团队拟写简明、可追溯的中文报告段落。",
}
PROMPT = (
    "[OrchMesh 验收] 请与合适的已发布助手协作，分工和顺序由你决定。"
    "为平台团队完成中文报告《内部智能体平台中 A2A 与 MCP 的职责分工》。"
    "只用附件 references.json 的公开官方资料摘要与核查日期，允许转交该附件。"
    "不联网、不虚构亲自访问经历。资料不足的地方注明未知，无需追问。"
    "说明各自解决的问题、能力边界以及组合使用的一个具体例子。"
    "你负责最终交付三个文件。report.md 和 report.html 都要有一级标题，"
    "内容一致，明确标出事实、推断、不确定项。每个格式都要有覆盖全部来源的"
    "可点击引用，重要论断标明出处，不添加其他链接。HTML 仅用静态排版和内联样式。"
    "将附件原样复制为 sources.json。请将三份文件一起提交供用户下载。"
)


def run_report(ex, db, sources):
    app = ex.app
    published = {}
    for name, role in ROLES.items():
        draft = app(
            "agents",
            name=name,
            description=role,
            tools=["execution"],
            instructions=role + "试运行只回复 READY。正式委派只用授权资料，"
            "不联网，缺失依据标为未知。只返回简短文字意见，供主助手合稿。",
        )
        published[ex.publish_trial(draft)] = name
    cid = ex.conversation()
    attachment = (
        app.client.post(
            f"conversations/{cid}/inputs",
            files={
                "file": (
                    "references.json",
                    json.dumps(sources, ensure_ascii=False).encode(),
                )
            },
        )
        .raise_for_status()
        .json()
    )
    start = len(ex.requests)
    root = app(
        f"conversations/{cid}/runs",
        request_id="live-report",
        text=PROMPT,
        delegable_file_ids=[attachment["id"]],
    )["id"]
    previous = []

    def progress():
        tasks = app.tasks(cid)
        states = [(t["name"], t["status"]) for t in tasks]
        if states != previous:
            emit("PROGRESS", states=states, requests=len(ex.requests))
            previous[:] = states
        if any(t["actions"] for t in tasks):
            raise RuntimeError("Unexpected user intervention")
        parent = next(t for t in tasks if t["id"] == root)
        if parent["status"] in {"succeeded", "failed", "cancelled", "expired"}:
            return parent, tasks

    try:
        parent, tasks = until(progress, "report delivery", seconds=480)
    except (TimeoutError, RuntimeError, KeyboardInterrupt):
        # Let the owner reclaim live guests before disposing of its database.
        app(f"conversations/{cid}/stop", task_id=root)
        app.wait(cid, root, "cancelled")
        raise
    rows = ex.requests[start:]
    collected = {
        result["task_id"]
        for row in rows
        for result in tool_results(row, "get_task_result")
        if result.get("status") == "succeeded" and result.get("result")
    }
    contributors = [
        published[t["agent_id"]]
        for t in tasks
        if t["parent_id"] == root
        and t["agent_id"] in published
        and t["id"] in collected
        and t["status"] == "succeeded"
    ]
    emit(
        "TRACE",
        contributors=contributors,
        calls=[r["calls"] for r in rows],
        **usage(ex.requests),
    )
    if parent["status"] != "succeeded" or not contributors:
        raise RuntimeError("A successful report requires collected collaborator work")
    # Waiting for a child can release a sandbox and open a new generation.
    for task in tasks:
        if task["sandbox"]:
            count = db.execute(
                "SELECT count(*) AS n FROM sandbox_binding WHERE task_id=%s",
                (task["id"],),
            ).fetchone()["n"]
            guest(db, task["id"], count=count)
    assert parent["sandbox"]
    files = {}
    for item in parent["artifacts"]:
        name = item["name"]
        if name not in NAMES or name in files:
            raise ValueError("Unexpected or duplicate report artifact")
        response = app.client.get("workspace/file", params={"path": item["path"]})
        response.raise_for_status()
        if len(response.content) != item["size"]:
            raise ValueError(f"Incomplete download of {name}")
        files[name] = response.content
    verify_report(files, sources)
    return files


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--live", action="store_true", required=True, help="incurs model charges"
    )
    parser.add_argument(
        "--sources",
        type=Path,
        required=True,
        help="Reviewed public JSON with checked_at and sources (title, url, notes)",
    )
    parser.add_argument(
        "--output",
        type=Path,
        required=True,
        help="New private directory outside the repository",
    )
    args = parser.parse_args()
    out = args.output
    if (
        out.exists()
        or out.is_symlink()
        or not out.parent.is_dir()
        or out.resolve().is_relative_to(ROOT)
    ):
        parser.error(
            "Choose a new directory outside the repository with an existing parent"
        )
    if not args.sources.is_file() or args.sources.stat().st_size > 24000:
        parser.error("Provide a public source file up to 24 KB")
    sources = json.loads(args.sources.read_text())
    check_sources(sources)
    settings = Settings()
    validate_model(settings)
    profile = settings.resolve_model()
    if profile.api != "openai-completions":
        parser.error("Use a Chat Completions profile")
    requests = []
    overrides = {
        "ORCHMESH_SANDBOX_IMAGE_DIR": str(image_path(settings)),
        "ORCHMESH_SANDBOX_DEPENDENCY_HOSTS": "[]",
        "ORCHMESH_TASK_REQUEST_LIMIT": "20",
        "ORCHMESH_MAX_TASKS_PER_ROOT": "5",
        "ORCHMESH_DEFAULT_MODEL": profile.key,
    }
    with (
        database() as pg,
        tempfile.TemporaryDirectory() as folder,
        meter(settings, profile, requests) as (port, spec),
    ):
        dsn, db = connect(*pg)
        overrides["ORCHMESH_MODELS"] = json.dumps([spec])
        with (
            db,
            api(
                Path(folder),
                SimpleNamespace(server_port=port),
                secrets.token_urlsafe(24),
                dsn,
                overrides=overrides,
            ) as app,
        ):
            files = run_report(
                Experiment(app, "report", requests, profile), db, sources
            )
            export_report(files, out)
            emit(
                "PASS",
                model=profile.id,
                downloads={k: len(v) for k, v in files.items()},
                sources=len(sources["sources"]),
                checked_at=sources["checked_at"],
            )


if __name__ == "__main__":
    main()
