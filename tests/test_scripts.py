import importlib
import os
import random
import shutil
import string
import subprocess
from argparse import Namespace

import pytest

from qubesbuilder.common import PROJECT_PATH

get_and_verify_source_module = importlib.import_module(
    "qubesbuilder.plugins.fetch.scripts.get-and-verify-source"
)
get_and_verify_source = get_and_verify_source_module.main
verify_git_obj = get_and_verify_source_module.verify_git_obj


def create_git_repository(repo_dir, env, sign_commit=False, sign_key=None):
    # Initialize the repository
    subprocess.run(
        [
            "git",
            "clone",
            "https://github.com/qubesos/qubes-core-qrexec",
            repo_dir,
        ],
        check=True,
        capture_output=True,
        env=env,
    )

    if sign_commit and sign_key:
        subprocess.run(
            ["git", "config", "user.signingkey", sign_key],
            capture_output=True,
            text=True,
            check=True,
            env=env,
            cwd=repo_dir,
        )

    # Add some commits to the repository
    for i in range(1, 5):
        with open(repo_dir / f"file{i}.txt", "w") as file:
            file.write(f"Content of file {i}")
        subprocess.run(
            ["git", "add", f"file{i}.txt"], check=True, cwd=repo_dir, env=env
        )
        commit_cmd = ["git", "commit", "-m", f"Commit {i}"]
        if sign_commit and sign_key:
            commit_cmd += ["-S"]
        subprocess.run(
            commit_cmd,
            check=True,
            capture_output=True,
            cwd=repo_dir,
            env=env,
        )


def export_key_to_file(key_id, output_dir, gnupg_dir):
    result = subprocess.run(
        ["gpg", "--export", "--armor", key_id],
        capture_output=True,
        text=True,
        check=True,
        env={"GNUPGHOME": gnupg_dir},
    )
    exported_key = result.stdout.strip()
    fingerprint = key_id
    output_filename = f"{output_dir}/{fingerprint}.asc"
    with open(output_filename, "w") as fd:
        fd.write(exported_key)


def create_keys_dir(destination_dir, key_ids, gnupg_dir):
    shutil.copytree(
        PROJECT_PATH / "qubesbuilder/plugins/fetch/keys", destination_dir
    )
    for key_id in key_ids:
        export_key_to_file(key_id, destination_dir, gnupg_dir)


def get_random_string(length):
    return "".join(random.choice(string.ascii_lowercase) for _ in range(length))


#
# get_and_verify_source
#


def create_dummy_args(
    component_repository,
    component_directory,
    git_branch="main",
    git_commit=None,
    shallow_clone=False,
    keys_dir=str(PROJECT_PATH / "qubesbuilder/plugins/fetch/keys"),
    fetch_only=False,
    fetch_versions_only=False,
    ignore_missing=False,
    clean=False,
    insecure_skip_checking=False,
    less_secure_signed_commits_sufficient=False,
    maintainers=None,
    minimum_distinct_maintainers=1,
    trust_all_keys=False,
):
    args = Namespace()

    if maintainers != []:
        # Add default maintainers being Marek and Simon if maintainers are
        # not explicitly an empty list
        maintainers = (maintainers or []) + [
            "0064428F455451B3EBE78A7F063938BA42CFA724",
            "274E12AB03F2FE293765FC06DA0434BC706E1FCF",
        ]
    else:
        maintainers = (
            maintainers if maintainers and isinstance(maintainers, list) else []
        )

    args.component_repository = component_repository
    args.component_directory = str(component_directory)
    args.keys_dir = keys_dir
    args.git_keyring_dir = str(component_directory / ".keyring")

    args.git_branch = git_branch
    args.git_commit = git_commit
    args.shallow_clone = shallow_clone
    args.fetch_only = fetch_only
    args.fetch_versions_only = fetch_versions_only
    args.ignore_missing = ignore_missing
    args.clean = clean
    args.insecure_skip_checking = insecure_skip_checking
    args.less_secure_signed_commits_sufficient = (
        less_secure_signed_commits_sufficient
    )
    args.maintainer = maintainers
    args.minimum_distinct_maintainers = minimum_distinct_maintainers
    args.trust_all_keys = trust_all_keys
    return args


def test_repository_does_not_invoke_askpass(monkeypatch, temp_directory):
    askpass = temp_directory / "askpass"
    marker = temp_directory / "askpass-called"

    askpass.write_text(
        "#!/bin/sh\n"
        "touch \"$ASKPASS_MARKER\"\n"
        "exit 1\n"
    )
    askpass.chmod(0o755)

    try:
        monkeypatch.setenv("SSH_ASKPASS", str(askpass))
        monkeypatch.setenv("ASKPASS_MARKER", str(marker))

        args = create_dummy_args(
            component_repository=(
                "https://github.com/"
                "QubesOS/this-repository-does-not-exist-hopefully.git"
            ),
            component_directory=temp_directory,
        )

        with pytest.raises(subprocess.CalledProcessError):
            get_and_verify_source(args)

        assert not marker.exists()
    finally:
        if marker.exists():
            marker.unlink()

def test_repository(temp_directory):
    args = create_dummy_args(
        component_repository="https://github.com/qubesos/qubes-core-vchan-xen",
        component_directory=temp_directory,
    )
    get_and_verify_source(args)
    assert (
        subprocess.run(
            ["git", "rev-parse", "--abbrev-ref", "HEAD"],
            capture_output=True,
            cwd=str(temp_directory),
            text=True,
        ).stdout.strip()
        == "main"
    )
    assert (temp_directory / "version").exists()


def test_repository_invalid_branch(temp_directory):
    args = create_dummy_args(
        component_repository="https://github.com/qubesos/qubes-core-vchan-xen",
        component_directory=temp_directory,
        git_branch="nonexistent",
    )
    with pytest.raises(subprocess.CalledProcessError) as e:
        get_and_verify_source(args)
    assert (
        b"fatal: Remote branch nonexistent not found in upstream origin\n"
        == e.value.stderr
    )


def test_non_qubesos_repository(capsys, temp_directory):
    args = create_dummy_args(
        component_directory=temp_directory,
        component_repository="https://github.com/fepitre/qubes-core-qrexec",
        git_branch="builderv2",
    )
    with pytest.raises(ValueError) as e:
        get_and_verify_source(args)
    (msg,) = e.value.args
    assert (
        msg == "---> Invalid commit 961bf3c7bd8cc5dc5335ee91afefbf7feb92c982."
    )


def test_non_qubesos_repository_with_maintainer_and_no_signed_tags(
    temp_directory,
):
    args = create_dummy_args(
        component_directory=temp_directory,
        component_repository="https://github.com/fepitre/qubes-core-qrexec",
        git_branch="builderv2",
        less_secure_signed_commits_sufficient=True,
        maintainers=["9FA64B92F95E706BF28E2CA6484010B5CDC576E2"],
    )
    get_and_verify_source(args)
    assert (
        subprocess.run(
            ["git", "rev-parse", "--abbrev-ref", "HEAD"],
            capture_output=True,
            cwd=str(temp_directory),
            text=True,
        ).stdout.strip()
        == "builderv2"
    )


def test_repository_no_version_tags(temp_directory):
    # We created a branch where we have deleted all version tags
    args = create_dummy_args(
        component_repository="https://github.com/fepitre/qubes-core-qrexec",
        component_directory=temp_directory,
        git_branch="builderv2-tests-1",
        fetch_versions_only=True,
    )
    with pytest.raises(ValueError) as e:
        get_and_verify_source(args)
    (msg,) = e.value.args
    assert "No version tag." == msg


def test_existing_repository_no_version_tags(capsys, temp_directory):
    component_repository = "https://github.com/fepitre/qubes-core-qrexec"
    git_branch = "builderv2-tests-1"
    subprocess.run(
        [
            "git",
            "clone",
            "-b",
            git_branch,
            component_repository,
            temp_directory,
        ],
        check=True,
        capture_output=True,
    )
    args = create_dummy_args(
        component_repository=component_repository,
        component_directory=temp_directory,
        git_branch=git_branch,
        fetch_versions_only=True,
    )
    get_and_verify_source(args)
    assert capsys.readouterr().out == "No version tag.\n"
    assert not (temp_directory / ".git/FETCH_HEAD").exists()


def test_existing_repository_with_version_tags(capsys, temp_directory):
    component_repository = "https://github.com/fepitre/qubes-core-qrexec"
    git_branch = "builderv2-tests-2"
    subprocess.run(
        [
            "git",
            "clone",
            "-b",
            git_branch,
            component_repository,
            temp_directory,
        ],
        check=True,
        capture_output=True,
    )
    args = create_dummy_args(
        component_repository=component_repository,
        component_directory=temp_directory,
        git_branch=git_branch,
        fetch_versions_only=True,
    )
    get_and_verify_source(args)
    assert (
        capsys.readouterr().out
        == "--> Verifying tags...\n---> Good tag 83fc687c10da7ca5625b13d4d1fadd400748c427.\n---> Good tag 76d34269f7910a17f186c4f819583faae404bb83.\n---> Good tag 644dd42e21b788abb7483c1ec0d4ab3a7d9d20aa.\nEnough distinct tag signatures. Found 1, mandatory minimum is 1.\n--> Merging...\n"
    )
    assert (temp_directory / ".git/FETCH_HEAD").exists()


def test_existing_repository_with_switching_branch(capsys, temp_directory):
    component_repository = "https://github.com/qubesos/qubes-core-qrexec"

    # Manually clone the repo
    subprocess.run(
        ["git", "clone", component_repository, temp_directory],
        check=True,
        capture_output=True,
    )

    # Ensure we are not on a version tag
    subprocess.run(
        ["git", "checkout", "53351ebf68d88e2fee06c761a9d5b1669b5713fc"],
        check=True,
        capture_output=True,
        cwd=temp_directory,
    )

    # Fetch latest version
    args = create_dummy_args(
        component_repository=component_repository,
        component_directory=temp_directory,
        fetch_versions_only=True,
        git_branch="release4.2",
    )
    get_and_verify_source(args)

    # Check if we have a version tag on HEAD
    vtag = subprocess.run(
        ["git", "tag", "--points-at=HEAD", "v*"],
        capture_output=True,
        text=True,
        cwd=temp_directory,
        check=True,
    ).stdout.strip()
    assert vtag.startswith("v")

    # Switch branch
    args = create_dummy_args(
        component_repository=component_repository,
        component_directory=temp_directory,
        git_branch="release4.1",
        fetch_versions_only=True,
    )
    get_and_verify_source(args)

    assert (
        "--> Switching branch from release4.2 branch to new release4.1\n--> Merging...\n"
        in capsys.readouterr().out
    )
    assert (temp_directory / ".git/FETCH_HEAD").exists()

    # Check if we have a version tag on HEAD
    vtag = subprocess.run(
        ["git", "tag", "--points-at=HEAD", "v*"],
        capture_output=True,
        text=True,
        cwd=temp_directory,
        check=True,
    ).stdout.strip()
    assert vtag.startswith("v")


def test_non_qubesos_repository_with_maintainer_and_signed_tag(
    temp_directory,
):
    args = create_dummy_args(
        component_directory=temp_directory,
        component_repository="https://github.com/fepitre/qubes-core-qrexec",
        git_branch="builderv2-tests-3",
        maintainers=["9FA64B92F95E706BF28E2CA6484010B5CDC576E2"],
    )
    get_and_verify_source(args)
    assert (
        subprocess.run(
            ["git", "rev-parse", "--abbrev-ref", "HEAD"],
            capture_output=True,
            cwd=str(temp_directory),
            text=True,
        ).stdout.strip()
        == "builderv2-tests-3"
    )


def test_repository_with_multiple_distinct_signatures(
    temp_directory, home_directory
):
    gnupg_dir = home_directory / "gnupg"
    remote_repo_dir = temp_directory / "remote_repo"
    repo_dir = temp_directory / "repo"
    key_ids = [
        "8B080B3E649B153AA44FE43E722F2B7B164FDEF7",
        "466110A602D13C7A5CD9DDF690A99E7695483BFE",
        "C1261D4BA94026D4EEBDCB485811E93DE307C3CE",
    ]
    env = {"GNUPGHOME": gnupg_dir, "HOME": home_directory}
    create_git_repository(remote_repo_dir, env)
    create_keys_dir(home_directory / "keys", key_ids, gnupg_dir)

    for key_id in key_ids:
        subprocess.run(
            ["git", "config", "user.signingkey", key_id],
            capture_output=True,
            text=True,
            check=True,
            env=env,
            cwd=remote_repo_dir,
        )
        subprocess.run(
            [
                "git",
                "tag",
                "-s",
                f"{get_random_string(8)}",
                "-m",
                f"Tag from {key_id}",
            ],
            capture_output=True,
            text=True,
            check=True,
            env=env,
            cwd=remote_repo_dir,
        )
    args = create_dummy_args(
        component_directory=repo_dir,
        component_repository=f"file://{remote_repo_dir}/",
        keys_dir=home_directory / "keys",
        minimum_distinct_maintainers=3,
        maintainers=[
            "8B080B3E649B153AA44FE43E722F2B7B164FDEF7",  # Key 1
            "466110A602D13C7A5CD9DDF690A99E7695483BFE",  # Key 2
            "C1261D4BA94026D4EEBDCB485811E93DE307C3CE",  # Key 3
        ],
    )
    get_and_verify_source(args)


def test_repository_with_multiple_non_distinct_signatures(
    temp_directory, home_directory
):
    gnupg_dir = home_directory / "gnupg"
    remote_repo_dir = temp_directory / "remote_repo"
    repo_dir = temp_directory / "repo"
    key_ids = [
        "8B080B3E649B153AA44FE43E722F2B7B164FDEF7",
        "8B080B3E649B153AA44FE43E722F2B7B164FDEF7",
        "8B080B3E649B153AA44FE43E722F2B7B164FDEF7",
        "466110A602D13C7A5CD9DDF690A99E7695483BFE",
    ]
    env = {"GNUPGHOME": gnupg_dir, "HOME": home_directory}
    create_git_repository(remote_repo_dir, env)
    create_keys_dir(home_directory / "keys", key_ids, gnupg_dir)

    for key_id in key_ids:
        subprocess.run(
            ["git", "config", "user.signingkey", key_id],
            capture_output=True,
            text=True,
            check=True,
            env=env,
            cwd=remote_repo_dir,
        )
        subprocess.run(
            [
                "git",
                "tag",
                "-s",
                f"{get_random_string(8)}",
                "-m",
                f"Tag from {key_id}",
            ],
            capture_output=True,
            text=True,
            check=True,
            env=env,
            cwd=remote_repo_dir,
        )
    args = create_dummy_args(
        component_directory=repo_dir,
        component_repository=f"file://{remote_repo_dir}/",
        keys_dir=home_directory / "keys",
        minimum_distinct_maintainers=3,
        maintainers=[
            "8B080B3E649B153AA44FE43E722F2B7B164FDEF7",  # Key 1
            "466110A602D13C7A5CD9DDF690A99E7695483BFE",  # Key 2
        ],
    )
    with pytest.raises(ValueError) as e:
        get_and_verify_source(args)
    (msg,) = e.value.args
    assert (
        msg
        == f"Not enough distinct tag signatures. Found 2, mandatory minimum is 3."
    )


def test_repository_with_multiple_distinct_signatures_not_in_maintainers(
    temp_directory, home_directory
):
    gnupg_dir = home_directory / "gnupg"
    remote_repo_dir = temp_directory / "remote_repo"
    repo_dir = temp_directory / "repo"
    key_ids = [
        "8B080B3E649B153AA44FE43E722F2B7B164FDEF7",
        "466110A602D13C7A5CD9DDF690A99E7695483BFE",
    ]
    env = {"GNUPGHOME": gnupg_dir, "HOME": home_directory}
    create_git_repository(remote_repo_dir, env)
    create_keys_dir(home_directory / "keys", key_ids, gnupg_dir)

    for key_id in key_ids:
        subprocess.run(
            ["git", "config", "user.signingkey", key_id],
            capture_output=True,
            text=True,
            check=True,
            env=env,
            cwd=remote_repo_dir,
        )
        subprocess.run(
            [
                "git",
                "tag",
                "-s",
                f"{get_random_string(8)}",
                "-m",
                f"Tag from {key_id}",
            ],
            capture_output=True,
            text=True,
            check=True,
            env=env,
            cwd=remote_repo_dir,
        )
    args = create_dummy_args(
        component_directory=repo_dir,
        component_repository=f"file://{remote_repo_dir}/",
        keys_dir=home_directory / "keys",
        minimum_distinct_maintainers=1,
    )
    with pytest.raises(ValueError) as e:
        get_and_verify_source(args)
    (msg,) = e.value.args
    assert (
        msg
        == f"Not enough distinct tag signatures. Found 0, mandatory minimum is 1."
    )


def _gpg_env(gnupg_dir, home):
    return dict(os.environ, GNUPGHOME=str(gnupg_dir), HOME=str(home))


def _gpg(gnupg_dir, home, *args):
    return subprocess.run(
        [
            "gpg",
            "--batch",
            "--pinentry-mode",
            "loopback",
            "--passphrase",
            "",
            *args,
        ],
        capture_output=True,
        text=True,
        check=True,
        env=_gpg_env(gnupg_dir, home),
    ).stdout


def _fingerprints(gnupg_dir, home, name):
    out = _gpg(gnupg_dir, home, "--with-colons", "--list-keys", name)
    return [
        line.split(":")[9]
        for line in out.splitlines()
        if line.startswith("fpr:")
    ]


def _create_key(gnupg_dir, home, name, signing_subkeys):
    uid = f"{name} Maintainer <{name}@example.invalid>"
    _gpg(
        gnupg_dir, home, "--quick-generate-key", uid, "ed25519", "sign", "never"
    )
    primary = _fingerprints(gnupg_dir, home, name)[0]
    keys = {"primary": primary}
    for index in range(signing_subkeys):
        before = _fingerprints(gnupg_dir, home, name)
        _gpg(
            gnupg_dir,
            home,
            "--quick-add-key",
            primary,
            "ed25519",
            "sign",
            "never",
        )
        after = _fingerprints(gnupg_dir, home, name)
        keys[f"sub{index + 1}"] = (set(after) - set(before)).pop()
    return keys


def _verify_signed_tags(temp_directory, home_directory, keys, signers, minimum):
    gnupg_dir = home_directory / "gnupg"
    keys_dir = home_directory / "keys"
    keys_dir.mkdir(exist_ok=True)
    fprs = {
        name: _create_key(gnupg_dir, home_directory, name, subkeys)
        for name, subkeys in keys.items()
    }
    for key in fprs.values():
        export_key_to_file(key["primary"], keys_dir, gnupg_dir)
    env = _gpg_env(gnupg_dir, home_directory)
    remote_repo_dir = temp_directory / "remote_repo"
    subprocess.run(
        ["git", "init", "-q", "-b", "main", remote_repo_dir],
        check=True,
        env=env,
    )
    git = [
        "git",
        "-c",
        "user.name=test",
        "-c",
        "user.email=t@localhost",
        "-c",
        "commit.gpgsign=false",
        "-c",
        "gpg.format=openpgp",
        "-c",
        "gpg.program=gpg",
    ]
    subprocess.run(
        git + ["commit", "-q", "--allow-empty", "-m", "init"],
        cwd=remote_repo_dir,
        check=True,
        env=env,
    )
    for index, (name, key) in enumerate(signers):
        subprocess.run(
            git
            + [
                "tag",
                "-u",
                f"{fprs[name][key]}!",
                "-s",
                f"tag{index}",
                "-m",
                f"tag{index}",
            ],
            cwd=remote_repo_dir,
            check=True,
            env=env,
        )
    args = create_dummy_args(
        component_directory=temp_directory / "repo",
        component_repository=f"file://{remote_repo_dir}/",
        keys_dir=keys_dir,
        maintainers=[],
        minimum_distinct_maintainers=minimum,
    )
    args.maintainer = [key["primary"] for key in fprs.values()]
    return args


def _valid_sig_output(validsig):
    return (
        b"[GNUPG:] NEWSIG\n"
        b"[GNUPG:] TRUST_ULTIMATE 0 pgp\n" + validsig + b"\n"
    )


@pytest.mark.parametrize(
    "validsig,expected",
    [
        (
            b"[GNUPG:] VALIDSIG "
            + b"a" * 40
            + b" 2026-01-01 0 0 4 0 22 8 00 "
            + b"B" * 40
            + b" future-arg",
            "B" * 40,
        ),
        (
            b"   [GNUPG:] VALIDSIG "
            + b"A" * 40
            + b" 2026-01-01 0 0 4 0 22 8 00 "
            + b"B" * 40,
            None,
        ),
        (
            b"[GNUPG:] VALIDSIG "
            + b"a" * 40
            + b" 2026-01-01 0 0 4 0 22 8 00 "
            + b"A" * 45,
            None,
        ),
        (
            b"[GNUPG:] VALIDSIG "
            + b"a" * 40
            + b" 2026-01-01 0 0 4 0 22 8 00 "
            + b"b" * 40,
            "B" * 40,
        ),
        (
            b"[GNUPG:] VALIDSIG " + b"c" * 64 + b" 2026-01-01 0 0 4 0 22 8 00",
            "C" * 64,
        ),
    ],
)
def test_verify_git_obj_validsig(
    monkeypatch, temp_directory, validsig, expected
):
    output = _valid_sig_output(validsig)
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *a, **kw: subprocess.CompletedProcess(a[0], 0, b"", output),
    )
    assert (
        verify_git_obj("gpg", temp_directory, temp_directory, "tag", "tag")
        == expected
    )


@pytest.mark.parametrize(
    "keys,signers,minimum,found",
    [
        ({"alice": 2}, [("alice", "sub1"), ("alice", "sub2")], 2, 1),
        ({"alice": 1}, [("alice", "primary"), ("alice", "sub1")], 2, 1),
        ({"alice": 1, "bob": 1}, [("alice", "sub1"), ("bob", "sub1")], 2, 2),
        ({"alice": 0}, [("alice", "primary")], 1, 1),
    ],
)
def test_repository_distinct_primary_keys(
    monkeypatch,
    capsys,
    temp_directory,
    home_directory,
    keys,
    signers,
    minimum,
    found,
):
    monkeypatch.setenv("HOME", str(home_directory))
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", "/dev/null")
    monkeypatch.setenv("GIT_CONFIG_SYSTEM", "/dev/null")
    args = _verify_signed_tags(
        temp_directory, home_directory, keys, signers, minimum
    )
    if found < minimum:
        with pytest.raises(ValueError) as e:
            get_and_verify_source(args)
        assert e.value.args == (
            f"Not enough distinct tag signatures. Found {found}, "
            f"mandatory minimum is {minimum}.",
        )
    else:
        get_and_verify_source(args)
        assert (
            f"Enough distinct tag signatures. Found {found}, "
            f"mandatory minimum is {minimum}." in capsys.readouterr().out
        )


def test_repository_with_signed_commit(capsys, temp_directory, home_directory):
    gnupg_dir = home_directory / "gnupg"
    remote_repo_dir = temp_directory / "remote_repo"
    repo_dir = temp_directory / "repo"
    key_ids = [
        "8B080B3E649B153AA44FE43E722F2B7B164FDEF7",
    ]
    env = {"GNUPGHOME": gnupg_dir, "HOME": home_directory}
    create_git_repository(
        remote_repo_dir,
        env,
        sign_commit=True,
        sign_key="8B080B3E649B153AA44FE43E722F2B7B164FDEF7",
    )
    create_keys_dir(home_directory / "keys", key_ids, gnupg_dir)

    args = create_dummy_args(
        component_directory=repo_dir,
        component_repository=f"file://{remote_repo_dir}/",
        keys_dir=home_directory / "keys",
        minimum_distinct_maintainers=3,
        maintainers=[
            "8B080B3E649B153AA44FE43E722F2B7B164FDEF7",  # Key 1
        ],
        less_secure_signed_commits_sufficient=True,
    )
    get_and_verify_source(args)
    assert (
        "does not have a signed tag. However, it is signed by a trusted key, and CHECK is set to signed-tag-or-commit. Accepting it anyway."
        in capsys.readouterr().out
    )


def test_repository_with_submodules(capsys, temp_directory, home_directory):
    args = create_dummy_args(
        component_repository="https://github.com/qubesos/qubes-vmm-xen-stubdom-linux",
        component_directory=temp_directory,
    )
    get_and_verify_source(args)
    assert "--> Updating submodules" in capsys.readouterr().out


def test_repository_with_submodules_change_url(capsys, temp_directory, home_directory):
    args = create_dummy_args(
        component_repository="https://github.com/qubesos/qubes-vmm-xen-windows-pvdrivers.git",
        component_directory=temp_directory,
        git_commit="388c821c173f294812302318cd55da9c07ca63b7",
        shallow_clone=False,
    )
    get_and_verify_source(args)
    assert "--> Updating submodules" in capsys.readouterr().out
    submodule = subprocess.run(
        ["git", "submodule", "status", "xenbus"],
        capture_output=True,
        text=True,
        cwd=temp_directory,
        check=True,
    ).stdout.strip()
    assert "e76d03e37550a0889c08be8e2a2caaf299d588c8" in submodule

    args = create_dummy_args(
        component_repository="https://github.com/qubesos/qubes-vmm-xen-windows-pvdrivers.git",
        component_directory=temp_directory,
        git_commit="e84be892def1dc55f3f27322f0a72a22b83741de",
        shallow_clone=False,
    )
    get_and_verify_source(args)
    assert "--> Updating submodules" in capsys.readouterr().out
    submodule = subprocess.run(
        ["git", "submodule", "status", "xenbus"],
        capture_output=True,
        text=True,
        cwd=temp_directory,
        check=True,
    ).stdout.strip()
    assert "1647577a1f2efbbb65c14c62c09b457f5755d1b5" in submodule


def test_repository_fetch_version_tag_earlier(capsys, temp_directory):
    component_repository = "https://github.com/fepitre/qubes-core-qrexec"
    # Fresh clone on branch having signed tag not being version tag
    args = create_dummy_args(
        component_repository=component_repository,
        component_directory=temp_directory,
        git_branch="builderv2-tests-4",
        fetch_versions_only=True,
    )
    get_and_verify_source(args)

    # Check if we have a version tag on HEAD
    vtag = subprocess.run(
        ["git", "tag", "--points-at=HEAD", "v*"],
        capture_output=True,
        text=True,
        cwd=temp_directory,
        check=True,
    ).stdout.strip()
    assert vtag.startswith("v")


def test_repository_fetch_specific_commit(capsys, temp_directory):
    component_repository = "https://github.com/fepitre/qubes-core-qrexec"
    # Fresh clone on specific commit id, without tags
    commit = "de25326d41b1abf519e9a30c5760d56a1c816b3a"
    args = create_dummy_args(
        component_repository=component_repository,
        component_directory=temp_directory,
        git_commit="de25326d41b1abf519e9a30c5760d56a1c816b3a",
    )
    get_and_verify_source(args)

    # Check if we have a version tag on HEAD
    actual_commit = subprocess.run(
        ["git", "show", "--format=%H", "-s"],
        capture_output=True,
        text=True,
        cwd=temp_directory,
        check=True,
    ).stdout.strip()
    assert commit == actual_commit


def test_repository_trust_all_keys(temp_directory):
    args = create_dummy_args(
        component_repository="https://github.com/qubesos/qubes-core-vchan-xen",
        component_directory=temp_directory,
        trust_all_keys=True,
        maintainers=[],
    )
    get_and_verify_source(args)
    assert (
        subprocess.run(
            ["git", "rev-parse", "--abbrev-ref", "HEAD"],
            capture_output=True,
            cwd=str(temp_directory),
            text=True,
        ).stdout.strip()
        == "main"
    )
    assert (temp_directory / "version").exists()


def test_repository_shallow_clone(temp_directory):
    args = create_dummy_args(
        component_repository="https://github.com/qubesos/qubes-core-vchan-xen",
        component_directory=temp_directory,
        shallow_clone=True,
    )
    get_and_verify_source(args)
    assert (
        subprocess.run(
            ["git", "rev-parse", "--is-shallow-repository"],
            capture_output=True,
            cwd=str(temp_directory),
            text=True,
        ).stdout.strip()
        == "true"
    )
    assert (temp_directory / "version").exists()
