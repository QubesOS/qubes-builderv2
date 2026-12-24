import subprocess
from pathlib import Path


def test_template_file_shared_root(tmp_path):
    functions = (
        Path(__file__).resolve().parents[1]
        / "qubesbuilder/plugins/template/scripts/functions.sh"
    )
    hook = tmp_path / "minimal" / "step_post.sh"
    hook.parent.mkdir()
    hook.touch()

    result = subprocess.run(
        [
            "bash",
            "-c",
            """
            VERBOSE=0
            source "$1"
            DIST=trixie
            TEMPLATE_CONTENT_DIR="$2/content"
            TEMPLATE_FLAVOR=minimal
            TEMPLATE_OPTIONS=""
            TEMPLATE_FLAVOR_DIR="+minimal:$2"
            getFileLocations hooks step.sh post
            printf '%s\\n' "${hooks[@]}"
            """,
            "bash",
            str(functions),
            str(tmp_path),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    assert result.stdout.splitlines() == [str(hook)]
