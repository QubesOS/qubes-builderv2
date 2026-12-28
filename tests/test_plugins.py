# The Qubes OS Project, http://www.qubes-os.org
#
# Copyright (C) 2026 Frédéric Pierret (fepitre) <frederic@invisiblethingslab.com>
#
# This program is free software; you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation; either version 2 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License along
# with this program. If not, see <https://www.gnu.org/licenses/>.
#
# SPDX-License-Identifier: GPL-3.0-or-later

import pytest
import importlib
import shutil
import subprocess

from qubesbuilder.component import QubesComponent
from qubesbuilder.config import Config
from qubesbuilder.distribution import QubesDistribution
from qubesbuilder.executors import ExecutorError
import qubesbuilder.log as qb_log
import qubesbuilder.plugins as qb_plugins
from qubesbuilder.plugins.sign import SignError
from qubesbuilder.plugins.sign_deb import DEBSignPlugin
from qubesbuilder.plugins.upload import UploadError, UploadPlugin


BUILDER_CONF = """\
executor:
  type: local
artifacts-dir: {artifacts_dir}
repository-publish:
  components: current-testing
"""


class DummyUnknownDist:
    distribution = "vm-custom"
    type = "custom"
    package_set = "vm"
    name = "custom"

    def is_rpm(self):
        return False

    def is_deb(self):
        return False

    def is_ubuntu(self):
        return False

    def is_archlinux(self):
        return False

    def is_windows(self):
        return False

    def __str__(self):
        return "dummy-custom"


@pytest.fixture
def config(tmp_path):
    artifacts_dir = tmp_path / "artifacts"
    artifacts_dir.mkdir()
    conf_file = tmp_path / "builder.yml"
    conf_file.write_text(BUILDER_CONF.format(artifacts_dir=artifacts_dir))
    return Config(conf_file)


@pytest.fixture(autouse=True)
def refresh_qb_logger(monkeypatch):
    """
    Tests reload logging module that makes QubesBuilderLogger
    referencing an incompatible logger class instance.
    Reload qubesbuilder.log and rebind the plugin module global
    to keep logger hierarchy creation stable across test files.
    """
    reloaded_log = importlib.reload(qb_log)
    monkeypatch.setattr(
        qb_plugins, "QubesBuilderLogger", reloaded_log.QubesBuilderLogger
    )


def _plugin(config, dist):
    return UploadPlugin(dist=dist, config=config, stage="upload")


@pytest.mark.parametrize(
    ("dist", "expected"),
    [
        (QubesDistribution("host-fc37"), True),
        (QubesDistribution("vm-bookworm"), True),
        (QubesDistribution("vm-archlinux"), True),
        (QubesDistribution("vm-win10"), True),
        (DummyUnknownDist(), False),
    ],
)
def test_supported_distribution(dist, expected):
    assert UploadPlugin.supported_distribution(dist) is expected


def test_run_requires_local_executor(config):
    plugin = _plugin(config, QubesDistribution("host-fc37"))
    plugin.executor = object()

    with pytest.raises(UploadError, match="only supports local executor"):
        plugin.run()


def test_run_skips_when_no_remote_path(config, monkeypatch):
    plugin = _plugin(config, QubesDistribution("host-fc37"))
    monkeypatch.setattr(
        plugin.executor,
        "run",
        lambda *args, **kwargs: pytest.fail(
            "executor.run should not be called"
        ),
    )

    plugin.run()


def test_run_rpm_upload_path(config, monkeypatch):
    config.set("repository-upload-remote-host", {"rpm": "/remote/rpm/r4.2"})
    plugin = _plugin(config, QubesDistribution("host-fc37"))

    commands = []
    monkeypatch.setattr(
        plugin.executor, "run", lambda cmd: commands.append(cmd)
    )

    plugin.run(repository_publish="unstable")

    assert len(commands) == 1
    assert "repository-publish/rpm/r4.2/unstable/host/fc37/" in commands[0][0]
    assert "/remote/rpm/r4.2/unstable/host/fc37/" in commands[0][0]


def test_run_deb_upload_paths(config, monkeypatch):
    config.set("repository-upload-remote-host", {"deb": "/remote/deb/r4.2"})
    plugin = _plugin(config, QubesDistribution("vm-bookworm"))

    monkeypatch.setattr(
        "qubesbuilder.plugins.upload.DEBRepoPlugin.get_debian_suite_from_repository_publish",
        lambda dist, repository_publish: "bookworm-testing",
    )

    commands = []
    monkeypatch.setattr(
        plugin.executor, "run", lambda cmd: commands.append(cmd)
    )

    plugin.run(repository_publish="current-testing")

    assert len(commands) == 2
    assert "repository-publish/deb/r4.2/vm/pool/" in commands[0][0]
    assert "/remote/deb/r4.2/vm/pool/" in commands[0][0]
    assert (
        "repository-publish/deb/r4.2/vm/dists/bookworm-testing/"
        in commands[1][0]
    )
    assert "/remote/deb/r4.2/vm/dists/bookworm-testing/" in commands[1][0]


def test_run_windows_uses_default_repository_publish(config, monkeypatch):
    config.set(
        "repository-upload-remote-host", {"windows": "/remote/windows/r4.2"}
    )
    config.set("repository-publish", {"components": "security-testing"})
    plugin = _plugin(config, QubesDistribution("vm-win10"))

    commands = []
    monkeypatch.setattr(
        plugin.executor, "run", lambda cmd: commands.append(cmd)
    )

    plugin.run()

    assert len(commands) == 1
    assert (
        "repository-publish/windows/r4.2/security-testing/vm/win10/"
        in commands[0][0]
    )
    assert "/remote/windows/r4.2/security-testing/vm/win10/" in commands[0][0]


def test_run_cannot_determine_directories(config):
    config.set("repository-upload-remote-host", {"custom": "/remote/custom"})
    plugin = _plugin(config, DummyUnknownDist())

    with pytest.raises(
        UploadError, match="Cannot determine directories to upload"
    ):
        plugin.run(repository_publish="unstable")


def test_run_wraps_executor_error(config, monkeypatch):
    config.set("repository-upload-remote-host", {"rpm": "/remote/rpm/r4.2"})
    plugin = _plugin(config, QubesDistribution("host-fc37"))

    def raise_executor_error(*args, **kwargs):
        raise ExecutorError("rsync-failed")

    monkeypatch.setattr(plugin.executor, "run", raise_executor_error)

    with pytest.raises(UploadError, match="Failed to upload to remote host"):
        plugin.run(repository_publish="unstable")


CHANGES = (
    "Format: 1.8\nChanged-By: Frédéric <test@localhost>\nChecksums-Sha1:\n"
    "{extra} 0 0 comp_1.0-1.dsc\n 0 0 comp_1.0-1_amd64.buildinfo\n"
)


@pytest.fixture
def deb_signer(config, home_directory, monkeypatch):
    if not shutil.which("debsign"):
        pytest.skip("debsign is required")
    monkeypatch.setenv("GNUPGHOME", str(home_directory / "gnupg"))
    monkeypatch.setenv("LC_ALL", "C.UTF-8")
    monkeypatch.setattr(QubesComponent, "get_source_commit_hash", lambda s: "")
    config.set("sign-key", {"deb": "632F8C69E01B25C9E0C3ADF2F360C0D259FB650C"})
    source = config.sources_dir / "comp"
    source.mkdir(parents=True)
    (source / ".qubesbuilder").write_text("vm:\n deb:\n  build: [debian]\n")
    (source / "version").write_text("1.0\n")
    plugin = DEBSignPlugin(
        component=QubesComponent(source),
        dist=QubesDistribution("vm-bookworm"),
        config=config,
        stage="sign",
    )
    build = plugin.get_dist_component_artifacts_dir("build")
    files = {
        "dsc": build / "comp_1.0-1.dsc",
        "debian": build / "comp_1.0-1.tar.xz",
        "buildinfo": build / "comp_1.0-1_amd64.buildinfo",
        "changes": build / "comp_1.0-1_amd64.changes",
    }
    info = {"package-type": "native", "packages": []}
    info.update({key: path.name for key, path in files.items()})
    plugin.save_dist_artifacts_info("build", "debian", info)
    files["dsc"].write_text("Format: 3.0 (native)\nSource: comp\n")
    files["debian"].write_text("")
    files["buildinfo"].write_text(
        "Format: 1.0\nChecksums-Sha1:\n 0 0 comp_1.0-1.dsc\n"
    )
    files["changes"].write_text(CHANGES.format(extra=""), encoding="utf-8")
    return plugin, files


def test_sign_deb_signs_recorded_files(deb_signer):
    plugin, files = deb_signer
    plugin.run()

    for key in ("dsc", "buildinfo", "changes"):
        subprocess.run(
            ["gpg", "--verify", files[key]], check=True, capture_output=True
        )


@pytest.mark.parametrize(
    "extra",
    [
        pytest.param(" 0 0 $(touch${IFS}MARKER).dsc\n", id="substitution"),
        pytest.param(" 0 0 `touch${IFS}MARKER`.buildinfo\n", id="backticks"),
        pytest.param(' 0 0 x";touch${IFS}MARKER;a=".dsc\n', id="quote-break"),
        pytest.param("X-Other: x $(touch${IFS}MARKER).dsc\n", id="other-field"),
        pytest.param(" 0 0 $(touch${IFS}MARKER)\vcomp_1.0-1.dsc\n", id="vtab"),
        pytest.param(
            " 0 0 $(touch${IFS}MARKER)\udcff comp_1.0-1.dsc\n", id="bad-utf8"
        ),
        pytest.param(" 0 0 ../outside.dsc\n", id="parent-directory"),
        pytest.param(" 0 0 other_1.0.dsc\n", id="other-dsc"),
    ],
)
def test_sign_deb_refuses_unexpected_names(deb_signer, tmp_path, extra):
    plugin, files = deb_signer
    marker = tmp_path / "marker"
    text = CHANGES.format(extra=extra.replace("MARKER", str(marker)))
    files["changes"].write_text(
        text, encoding="utf-8", errors="surrogateescape"
    )

    with pytest.raises(SignError) as error:
        plugin.run()

    assert not marker.exists()
    assert "Unexpected line" in str(error.value)
    assert files["changes"].read_text(errors="surrogateescape") == text


@pytest.mark.parametrize("key", ["changes", "dsc", "buildinfo"])
def test_sign_deb_refuses_symlinked_files(deb_signer, tmp_path, key):
    plugin, files = deb_signer
    files[key].rename(tmp_path / "moved")
    files[key].symlink_to(tmp_path / "moved")

    with pytest.raises(SignError, match="is not a file"):
        plugin.run()
