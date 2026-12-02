"""The CI workflows run third-party actions with the repository's token. Each action is pinned to a full commit
SHA (a tag can be moved to other code), and each workflow asks only for read access (security L6)."""

import re
from pathlib import Path

import pytest

WORKFLOWS = Path(__file__).resolve().parents[2] / ".github" / "workflows"
FILES = sorted(WORKFLOWS.glob("*.yml")) + sorted(WORKFLOWS.glob("*.yaml"))

pytestmark = pytest.mark.skipif(not FILES, reason="no .github folder here (the Docker image has only backend/)")


@pytest.mark.parametrize("path", FILES, ids=lambda p: p.name)
def test_every_action_is_pinned_by_commit_sha_with_its_version(path):
    uses = re.findall(r"^\s*-?\s*uses:\s*(\S+)(.*)$", path.read_text(), re.M)
    assert uses
    for target, rest in uses:
        if target.startswith("./") or target.startswith("docker://"):
            continue
        assert re.fullmatch(r"[\w.-]+/[\w./-]+@[0-9a-f]{40}", target), target
        assert re.search(r"#\s*v\d+\.\d+\.\d+", rest), f"{target} has no version comment"


@pytest.mark.parametrize("path", FILES, ids=lambda p: p.name)
def test_every_workflow_asks_only_to_read_the_code(path):
    text = path.read_text()
    assert re.search(r"^permissions:\s*\n\s+contents:\s*read\s*$", text, re.M)
    assert "write" not in re.sub(r"#.*", "", text).split("jobs:")[0]
