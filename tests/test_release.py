"""Check release prompts and arguments without access to Git or GitHub."""

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from bundesrecht import __version__

pytestmark = pytest.mark.skipif(
    sys.version_info < (3, 11) or sys.platform == "win32",
    reason="The release script requires Bash on a Unix system and tomllib",
)


@pytest.fixture
def run_release(tmp_path):
    """Expose only the script's local tools and record simulated release actions."""
    for tool in ("bash", "awk", "dirname"):
        path = shutil.which(tool)
        if not path:
            pytest.skip(f"Missing release tool: {tool}")
        (tmp_path / tool).symlink_to(path)
    (tmp_path / "python3").symlink_to(sys.executable)
    script = Path(__file__).resolve().parents[1] / "scripts" / "release.sh"
    commands = r"""
git() {
    if [[ $1 == branch ]]
    then
        echo main
    elif [[ $* == "rev-parse HEAD" || $* == "ls-remote origin refs/heads/main" ]]
    then
        echo abc123
    elif [[ $1 == rev-parse || $1 == ls-remote ]]
    then
        return 1
    elif [[ $1 == tag || $1 == push ]]
    then
        echo "$1" >&2
    else
        [[ $1 == status ]]
    fi
}
gh() {
    if [[ $1 == auth ]]
    then
        return 0
    fi
    [[ $2 == create ]] || return 1
    printf '%s\n' "$@" >&2
}
source "$0"
"""

    def run(answers):
        return subprocess.run(
            [tmp_path / "bash", "-c", commands, str(script)],
            env={"PATH": str(tmp_path)},
            input=answers,
            capture_output=True,
            text=True,
            timeout=10,
        )

    return run


@pytest.mark.parametrize("summary", ["", "   ", r"- Fix §§, $refs and \paths *"])
def test_release_summary_precedes_generated_notes(run_release, summary):
    result = run_release(f"{summary}\ny\n")
    assert result.returncode == 0, result.stderr
    before, prompt, _ = result.stdout.partition("Continue? [y/N] ")
    assert prompt
    assert "summary" in before.lower()
    if summary.strip():
        assert summary in before
    tag = f"v{__version__}"
    actions = ["tag", "push", "release", "create", tag, "--title", tag]
    notes = ["--notes", summary] if summary.strip() else []
    assert result.stderr.splitlines() == [
        *actions,
        "--generate-notes",
        *notes,
        "--verify-tag",
    ]


@pytest.mark.parametrize("answers", ["", "Fix grouping\n", "Fix grouping\nn\n"])
def test_release_requires_confirmation_after_summary(run_release, answers):
    result = run_release(answers)
    assert result.returncode != 0
    assert result.stderr.strip() == "Error: release cancelled"
