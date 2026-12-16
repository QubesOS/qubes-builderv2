import importlib.machinery
import importlib.util
import logging
import os
import shutil
import subprocess

import pytest

from qubesbuilder.common import PROJECT_PATH
from qubesbuilder.executors import ExecutorError
from qubesbuilder.executors.container import ContainerExecutor

TEMPLATE = "qubes-template-titi"
TEMPLATE_RPM = f"{TEMPLATE}-4.3.0-1.noarch.rpm"

KICKSTART = """
repo --name=installer --baseurl=file:///tmp/qubes-installer/yum/installer/
repo --name=qubes-host --baseurl=file:///tmp/qubes-installer/yum/qubes-host/
repo --name=qubes-templates --gpgkey=file:///tmp/qubes-installer/qubes-release/RPM-GPG-KEY-qubes-templates-titi --baseurl=file:///builder/templates-repo/ --ignoregroups=true

%packages
qubes-template-titi
%end
"""

COMPS = """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE comps PUBLIC "-//Red Hat, Inc.//DTD Comps info//EN" "comps.dtd">
<comps>
</comps>
"""

SPEC = """
Name: {name}
Version: 4.3.0
Release: 1
Summary: Titi template
License: GPLv2
BuildArch: noarch
%description
Titi template
%files
"""

# Makefile targets run by the installer plugin for each stage
TARGETS = {
    "init-cache": [
        "iso-parse-kickstart",
        "iso-templates-cache",
        "iso-templates-verify",
    ],
    "prep": [
        "iso-prepare",
        "iso-parse-kickstart",
        "iso-templates-verify",
        "iso-packages-anaconda",
    ],
}


@pytest.fixture(scope="module")
def rpms(tmp_path_factory):
    """
    Template RPM unsigned, signed by titi or toto, and titi package
    """
    if not (shutil.which("rpmbuild") and shutil.which("rpmsign")):
        pytest.skip("rpmbuild and rpmsign are required")
    tmp = tmp_path_factory.mktemp("rpms")
    gnupg = tmp / "gnupg"
    gnupg.mkdir(mode=0o700)
    # We ignore user rpm macros and keyring
    env = {**os.environ, "HOME": str(tmp), "GNUPGHOME": str(gnupg)}
    for key in ("titi", "toto"):
        subprocess.run(
            ["gpg", "--batch", "--passphrase", "", "--quick-gen-key"]
            + [key, "ed25519", "sign", "never"],
            check=True,
            capture_output=True,
            env=env,
        )
    with open(tmp / "RPM-GPG-KEY-qubes-templates-titi", "w") as f:
        subprocess.run(
            ["gpg", "--armor", "--export", "titi"],
            check=True,
            stdout=f,
            env=env,
        )
    for name in (TEMPLATE, "titi"):
        spec = tmp / f"{name}.spec"
        spec.write_text(SPEC.format(name=name))
        subprocess.run(
            ["rpmbuild", "-bb", "-D", f"_topdir {tmp}/rpmbuild", spec],
            check=True,
            capture_output=True,
            env=env,
        )
    result = {"key": tmp / "RPM-GPG-KEY-qubes-templates-titi"}
    variants = {
        "unsigned": (TEMPLATE_RPM, None),
        "titi": (TEMPLATE_RPM, "titi"),
        "toto": (TEMPLATE_RPM, "toto"),
        "not-template": ("titi-4.3.0-1.noarch.rpm", "titi"),
    }
    for variant, (filename, signer) in variants.items():
        (tmp / variant).mkdir()
        rpm = tmp / variant / filename
        shutil.copy(tmp / "rpmbuild/RPMS/noarch" / filename, rpm)
        if signer:
            subprocess.run(
                ["rpmsign", "--addsign", "-D", f"_gpg_name {signer}"]
                + ["-D", f"_gpg_path {gnupg}", rpm],
                check=True,
                capture_output=True,
                env=env,
            )
        result[variant] = rpm
    return result


def run_installer(tmp_path, rpms, stage, cache=None, repo=None):
    """
    Run installer stage Makefile targets as the installer plugin does
    """
    executor = ContainerExecutor("docker", "qubes-builder-fedora:latest")

    release = tmp_path / "qubes-release"
    (release / "comps").mkdir(parents=True)
    (release / "comps/comps-dom0.xml").write_text(COMPS)
    (release / "version").write_text("4.3\n")
    # Placeholder copied by iso-prepare and never imported
    shutil.copy(rpms["key"], release / "RPM-GPG-KEY-fedora-41-primary")
    shutil.copy(rpms["key"], release)

    kickstart = tmp_path / "titi.ks"
    kickstart.write_text(KICKSTART)

    # Installer templates cache and kickstart template repository
    templates = tmp_path / "templates"
    templates_repo = tmp_path / "templates-repo"
    templates.mkdir()
    templates_repo.mkdir()
    if cache:
        shutil.copy(rpms[cache], templates)
    if repo:
        shutil.copy(rpms[repo], templates_repo)

    out = tmp_path / "out"
    out.mkdir()

    environment = {
        "DIST": "fc41",
        "INSTALLER_KICKSTART": f"{executor.get_builder_dir()}/titi.ks",
        "TEMPLATE_PACKAGES": TEMPLATE,
    }
    copy_in = [
        (
            PROJECT_PATH / "qubesbuilder/plugins/installer",
            executor.get_plugins_dir(),
        ),
        (release, executor.get_sources_dir()),
        (kickstart, executor.get_builder_dir()),
        (templates, executor.get_repository_dir()),
        (templates_repo, executor.get_builder_dir()),
    ]
    if stage == "init-cache":
        copy_out = [(executor.get_repository_dir() / "templates", out)]
    else:
        copy_out = [(executor.get_plugins_dir() / "installer/work", out)]
    cmd = [
        f"createrepo_c -q {executor.get_builder_dir()}/templates-repo",
        f"sudo --preserve-env={','.join(environment)} make -C "
        f"{executor.get_plugins_dir()}/installer {' '.join(TARGETS[stage])}",
    ]
    executor.run(cmd, copy_in, copy_out, environment=environment)
    return out


def test_installer_init_cache_template_signed(tmp_path, rpms):
    out = run_installer(tmp_path, rpms, "init-cache", repo="titi")
    assert (out / "templates" / TEMPLATE_RPM).exists()


@pytest.mark.parametrize("signer", ["unsigned", "toto"])
def test_installer_init_cache_template_not_signed(
    tmp_path, rpms, signer, caplog
):
    caplog.set_level(logging.DEBUG, logger="executor")
    with pytest.raises(ExecutorError):
        run_installer(tmp_path, rpms, "init-cache", repo=signer)
    assert "SIGNATURES NOT OK" in caplog.text


@pytest.mark.parametrize("signer", ["unsigned", "toto"])
def test_installer_prep_repo_template_not_signed(
    tmp_path, rpms, signer, caplog
):
    # Relies on dnf-3 pinned by commit 6a69649084
    caplog.set_level(logging.DEBUG, logger="executor")
    with pytest.raises(ExecutorError):
        run_installer(tmp_path, rpms, "prep", repo=signer)
    assert "GPG check FAILED" in caplog.text


def test_installer_prep_cached_template_signed(tmp_path, rpms):
    out = run_installer(tmp_path, rpms, "prep", cache="titi")
    assert list(out.glob(f"work/*/x86_64/os/Packages/{TEMPLATE_RPM}"))


@pytest.mark.parametrize("signer", ["unsigned", "toto"])
def test_installer_prep_cached_template_not_signed(
    tmp_path, rpms, signer, caplog
):
    caplog.set_level(logging.DEBUG, logger="executor")
    with pytest.raises(ExecutorError):
        run_installer(tmp_path, rpms, "prep", cache=signer)
    assert "SIGNATURES NOT OK" in caplog.text


def test_installer_prep_cached_template_shadows_signed(tmp_path, rpms, caplog):
    caplog.set_level(logging.DEBUG, logger="executor")
    with pytest.raises(ExecutorError):
        run_installer(tmp_path, rpms, "prep", cache="unsigned", repo="titi")
    assert "SIGNATURES NOT OK" in caplog.text


def test_installer_prep_cached_not_template(tmp_path, rpms, caplog):
    caplog.set_level(logging.DEBUG, logger="executor")
    with pytest.raises(ExecutorError):
        run_installer(tmp_path, rpms, "prep", cache="not-template")
    assert "Invalid template package 'titi'" in caplog.text


def test_verify_templates_get_keys(tmp_path, capsys):
    path = (
        PROJECT_PATH / "qubesbuilder/plugins/installer/scripts/verify-templates"
    )
    loader = importlib.machinery.SourceFileLoader("verify_templates", str(path))
    module = importlib.util.module_from_spec(
        importlib.util.spec_from_loader(loader.name, loader)
    )
    loader.exec_module(module)
    (tmp_path / "titi.repo").write_text(
        "[fedora]\n"
        "gpgkey=file:///etc/pki/rpm-gpg/RPM-GPG-KEY-fedora\n"
        "[titi]\n"
        "gpgkey=file:///tmp/titi%20key file://localhost/tmp/toto,https://toto/key\n"
    )
    assert module.get_keys(tmp_path, ["fedora"]) == [
        "/tmp/titi key",
        "/tmp/toto",
    ]
    assert "ignoring key 'https://toto/key'" in capsys.readouterr().err
