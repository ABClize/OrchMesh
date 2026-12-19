"""A Skill is data. Importing one must not run any package code."""

import pytest

from orchmesh.platform.skills import prepare_bundle
from orchmesh.platform.tool_errors import PlatformToolError


async def test_parse_one_package_preserves_manual_policy_and_resources(tmp_path):
    (tmp_path / "SKILL.md").write_text(
        "---\nname: manual-one\ndescription: 中文说明\ndisable-model-invocation: true\n"
        "user-invocable: true\ncontext: fork\n---\nHello world."
    )
    (tmp_path / "run.py").write_text("raise RuntimeError()")
    result = await prepare_bundle(tmp_path)
    assert result.definition["name"] == "manual-one"
    assert result.definition["content"] == "Hello world."
    assert result.definition["invocation"] == {
        "modelInvocable": False,
        "userInvocable": True,
    }
    assert any("context" in w for w in result.definition["warnings"])
    assert len(result.files) == 2


@pytest.mark.parametrize(
    ("head", "code"),
    [
        ("not a skill", "SKILL_FRONTMATTER_REQUIRED"),
        ("---\nname: valid\n---", "SKILL_METADATA_REQUIRED"),
        ("---\nname: BAD_NAME\ndescription: hi\n---", "SKILL_NAME_INVALID"),
        ("---\nname: good\ndescription: []\n---", "SKILL_METADATA_REQUIRED"),
        ("---\nname: good\ndescription: [\n---", "SKILL_YAML_INVALID"),
        ("---\nname: good\nname: other\ndescription: hi\n---", "SKILL_YAML_INVALID"),
        (
            "---\nname: good\ndescription: hi\nuser-invocable: yes\n---",
            "SKILL_INVOCATION_INVALID",
        ),
    ],
)
async def test_invalid_frontmatter_never_echoes_the_payload(tmp_path, head, code):
    (tmp_path / "SKILL.md").write_text(head + "\nCANARY")
    with pytest.raises(PlatformToolError) as error:
        await prepare_bundle(tmp_path)
    assert error.value.code == code
    assert "CANARY" not in str(error.value)
