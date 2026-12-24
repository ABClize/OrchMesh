"""Offline checks for the live report acceptance criteria."""

import json

import pytest
from live_report import verify_report

REFERENCES = {
    "checked_at": "2026-12-23",
    "sources": [
        {"title": host, "url": f"https://{host}/{topic}/", "notes": "Sample"}
        for host in ("a2a-protocol.org", "modelcontextprotocol.io")
        for topic in ("specification", "sdk")
    ],
}


def sample():
    text = "内部智能体平台中 A2A 与 MCP 的职责分工。事实、推断、不确定项。"
    urls = [s["url"] for s in REFERENCES["sources"]]
    return {
        "sources.json": json.dumps(REFERENCES).encode(),
        "report.md": ("# " + text + "\n".join(f"[来源]({u})" for u in urls)).encode(),
        "report.html": (
            f"<html><body><h1>{text}</h1>"
            + "".join(f'<a href="{u}">来源</a>' for u in urls)
            + "</body></html>"
        ).encode(),
    }


def test_only_exact_dated_sources_are_accepted():
    files = sample()
    verify_report(files, REFERENCES)
    files["sources.json"] = files["sources.json"].replace(b"2026-12-23", b"2000-01-01")
    with pytest.raises(ValueError, match="sources.json"):
        verify_report(files, REFERENCES)


@pytest.mark.parametrize("name", ["report.md", "report.html"])
def test_wrong_or_missing_citations_fail_even_with_intact_sources(name):
    files = sample()
    files[name] = files[name].replace(
        b"https://a2a-protocol.org/sdk/", b"https://example.org"
    )
    with pytest.raises(ValueError, match=name):
        verify_report(files, REFERENCES)


@pytest.mark.parametrize(
    "invalid",
    [b"<script>alert(1)</script>", b'<img src="x">', b"<div onclick='test()'></div>"],
)
def test_active_preview_fails(invalid):
    files = sample()
    files["report.html"] += invalid
    with pytest.raises(ValueError, match="report.html"):
        verify_report(files, REFERENCES)


@pytest.mark.parametrize("name", ["report.md", "report.html"])
def test_links_without_the_requested_distinctions_fail(name):
    files = sample()
    files[name] = files[name].replace("不确定".encode(), b"")
    with pytest.raises(ValueError, match=name):
        verify_report(files, REFERENCES)


def test_reviewed_input_excludes_unrelated_hosts():
    from live_report import check_sources

    check_sources(REFERENCES)
    bad = json.loads(json.dumps(REFERENCES))
    bad["sources"][0]["url"] = "https://a2a-protocol.org@other.invalid/docs"
    with pytest.raises(ValueError, match="URL"):
        check_sources(bad)


def test_export_preserves_downloads_without_overwrite(tmp_path):
    from live_report import export_report

    files = sample()
    out = tmp_path / "result"
    export_report(files, out)
    assert {p.name: p.read_bytes() for p in out.iterdir()} == files
    with pytest.raises(FileExistsError):
        export_report(files, out)


def test_preview_does_not_silently_import_external_css():
    files = sample()
    files["report.html"] += b'<style>@import "https://other.invalid/style";</style>'
    with pytest.raises(ValueError, match="report.html"):
        verify_report(files, REFERENCES)


def test_present_but_undownloaded_file_fails():
    files = sample()
    del files["report.html"]
    with pytest.raises(ValueError, match="report.html"):
        verify_report(files, REFERENCES)
