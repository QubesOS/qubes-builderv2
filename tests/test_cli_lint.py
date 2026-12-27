# SPDX-License-Identifier: GPL-3.0-or-later
import subprocess

import pytest

from qubesbuilder.common import PROJECT_PATH
from qubesbuilder.config import Config


def lint(path, *args):
    return subprocess.run(
        [str(PROJECT_PATH / "qb"), "--builder-conf", str(path), "lint", *args],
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
    result = lint(path, "--strict")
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


def test_lint_multiple_errors(tmp_path):
    path = tmp_path / "builder.yml"
    path.write_text(
        'skip-git-fetch: "false"\n'
        "executor: {type: dokcer}\n"
        "components: kernel\n"
        "qubes-release: banana\n"
        "min-age-days: -1\n"
        "templates: [{test: {dist: 123}}]\n"
    )
    result = lint(path)
    assert result.returncode == 1
    for line, message in enumerate(
        [
            "skip-git-fetch",
            "unknown executor type",
            "components must be a list",
            "invalid qubes-release",
            "min-age-days",
            "invalid value for 'dist'",
        ],
        1,
    ):
        assert any(
            f"builder.yml, line {line}" in s and message in s
            for s in result.stderr.splitlines()
        )
    assert "Did you mean 'docker'?" in result.stderr


@pytest.mark.parametrize(
    "data, message",
    [
        ("components: [kernel, kernel]", "duplicate component name"),
        ("components: [{kernel: {}, core-admin: {}}]", "one component"),
        (
            "templates: [{foo: {dist: fc44}}, {foo: {dist: fc44}}]",
            "duplicate template name",
        ),
        ("distributions: [vm-fc44, vm-fc44]", "duplicate distribution name"),
        (
            "components: [{foo: {packages: 'false'}}]",
            "packages must be a boolean",
        ),
        ("timeout: true", "timeout must be an integer"),
        ("executor: {options: []}", "options must be a mapping"),
        ("+components: wrong", "components must be a list"),
    ],
)
def test_lint_bad_structure(tmp_path, data, message):
    path = tmp_path / "builder.yml"
    path.write_text(data)
    result = lint(path)
    assert result.returncode == 1
    assert message in result.stderr


def test_lint_warnings(tmp_path):
    path = tmp_path / "builder.yml"
    path.write_text(
        "templats: []\nstages: [biuld, init-cache, list-deps]\n"
        "plugin-setting: true\n"
        "insecure-skip-checking: [foo, bar]\n"
        "less-secure-signed-commits-sufficient: [foo]\n"
        "components: [{bar: {verification-mode: signed-tag}}]\n"
    )
    for args, code in [((), 0), (("--strict",), 1)]:
        result = lint(path, *args)
        assert result.returncode == code
        assert "Did you mean 'templates'?" in result.stderr
        assert "Did you mean 'build'?" in result.stderr
        assert "plugin-setting" in result.stderr
        assert "conflicting verification settings" in result.stderr
        assert "verification-mode overrides" in result.stderr
        assert result.stderr.count("warning:") == 5


@pytest.mark.parametrize(
    "scope",
    [
        "stages: STAGES",
        "distributions: [{vm-fc44: {stages: STAGES}}]",
        "components: [{foo: {stages: STAGES}}]",
        "components: [{foo: {vm: {stages: STAGES}}}]",
        "components: [{foo: {vm-fc44: {stages: STAGES}}}]",
    ],
)
def test_lint_executor_overrides(tmp_path, scope):
    path = tmp_path / "builder.yml"
    path.write_text(
        scope.replace("STAGES", "[{build: {executor: {type: bad}}}]")
    )
    result = lint(path)
    assert result.returncode == 1
    assert "unknown executor type" in result.stderr


def test_lint_includes(tmp_path):
    path = tmp_path / "builder.yml"
    base = tmp_path / "base.yml"
    path.write_text(
        "include: [base.yml, base.yml]\n+components: [{kernel: {branch: main}}]\n"
    )
    base.write_text("components: [kernel]\nexecutor: {type: qubes}\n")
    assert lint(path, "--strict").returncode == 0
    base.write_text("include: [./builder.yml]\n")
    result = lint(path)
    assert result.returncode == 1
    assert "Circular include" in result.stderr
