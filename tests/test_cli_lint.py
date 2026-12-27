# SPDX-License-Identifier: GPL-3.0-or-later
import subprocess

import pytest

from qubesbuilder.common import PROJECT_PATH
from qubesbuilder.config import Config


def lint(path):
    return subprocess.run(
        [str(PROJECT_PATH / "qb"), "--builder-conf", str(path), "lint"],
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.mark.parametrize(
    "path",
    sorted((PROJECT_PATH / "example-configs").glob("*.yml"))
    + sorted((PROJECT_PATH / "tests").glob("builder-ci*.yml")),
    ids=lambda path: path.name,
)
def test_lint_builder_configs(path):
    result = lint(path)
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize(
    "entry, message",
    [
        ("debian-12-xfce: {dist: bullseye, flavor: xfce}", "bullseye"),
        (
            "debian-12-xfce: {dist: bookworm, flavor: minimal}",
            "expected flavor",
        ),
        ("debian-12-xfce: {dist: bookworm}", "expected flavor"),
        ("fedora-43: {dist: fc42}", "fc42"),
        ("centos-stream-8: {dist: fc38}", "fc38"),
        ("custom: {dist: bookworm, flavour: xfce}", "unknown template key"),
        ("custom: {dist: bookworm, options: minimal}", "invalid value"),
        ("custom: {dist: host-fc44}", "Invalid provided distribution"),
        ("custom: {dist: bookworm}, other: {}", "one template"),
    ],
)
def test_lint_invalid_template(tmp_path, entry, message):
    path = tmp_path / "builder.yml"
    path.write_text(f"templates: [{{{entry}}}]\n")
    result = lint(path)
    assert result.returncode == 1
    assert message in result.stderr


def test_lint_duplicate_in_include(tmp_path):
    path = tmp_path / "builder.yml"
    path.write_text("include: [base.yml]\n")
    base = tmp_path / "base.yml"
    base.write_text(
        "templates:\n"
        "  - custom:\n"
        "      dist: bookworm\n"
        "      flavor: minimal\n"
        "      flavor: xfce\n"
    )
    result = lint(path)
    assert result.returncode == 1
    assert "Duplicate key 'flavor'" in result.stderr
    assert "base.yml" in result.stderr
    assert "line 5" in result.stderr
    # Regular builder invocations retain their existing YAML semantics.
    assert Config(path).get_templates()[0].flavor == "xfce"


def test_lint_effective_templates(tmp_path):
    path = tmp_path / "builder.yml"
    (tmp_path / "base.yml").write_text(
        "templates:\n"
        "  - debian-12-xfce: &base {dist: vm-bookworm, flavor: minimal}\n"
        "  - custom: {<<: *base, flavor: custom}\n"
        "  - fedora-44-gnome: {dist: fc44}\n"
    )
    path.write_text(
        "include: [base.yml]\n"
        "+templates:\n"
        "  - debian-12-xfce: {flavor: xfce}\n"
    )
    result = lint(path)
    assert result.returncode == 0, result.stderr
    path.write_text("include: [base.yml]\n")
    result = lint(path)
    assert result.returncode == 1
    assert "debian-12-xfce" in result.stderr
