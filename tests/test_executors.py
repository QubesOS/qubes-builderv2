import os
import subprocess
import tempfile
from pathlib import Path

import pytest

from qubesbuilder.exc import QubesBuilderError
from qubesbuilder.executors import Executor, ExecutorError
from qubesbuilder.executors.container import ContainerExecutor
from qubesbuilder.executors.local import LocalExecutor
from qubesbuilder.executors.qubes import (
    LinuxQubesExecutor,
    build_run_cmd,
    build_run_cmd_and_list,
    encode_for_vmexec,
    quote_and_list,
    quote_list,
)


class MockExecutor(Executor):
    def copy_in(self, *args, **kwargs):
        pass

    def copy_out(self, *args, **kwargs):
        pass

    def run(self, *args, **kwargs):
        pass

    def get_user(self):
        pass

    def get_group(self):
        pass


class MockExecutorWithError(Executor):
    def copy_in(self, *args, **kwargs):
        raise ExecutorError("Copy in error")

    def copy_out(self, *args, **kwargs):
        raise ExecutorError("Copy out error")

    def run(self, *args, **kwargs):
        raise ExecutorError("Run error")

    def get_user(self):
        raise NotImplementedError

    def get_group(self):
        raise NotImplementedError


def test_executor_get_builder_dir():
    executor = MockExecutor()
    assert executor.get_builder_dir() == Path("/builder")


def test_executor_get_build_dir():
    executor = MockExecutor()
    assert executor.get_build_dir() == Path("/builder/build")


def test_executor_get_plugins_dir():
    executor = MockExecutor()
    assert executor.get_plugins_dir() == Path("/builder/plugins")


def test_executor_get_sources_dir():
    executor = MockExecutor()
    assert executor.get_sources_dir() == Path("/builder/sources")


def test_executor_get_distfiles_dir():
    executor = MockExecutor()
    assert executor.get_distfiles_dir() == Path("/builder/distfiles")


def test_executor_get_repository_dir():
    executor = MockExecutor()
    assert executor.get_repository_dir() == Path("/builder/repository")


def test_executor_get_cache_dir():
    executor = MockExecutor()
    assert executor.get_cache_dir() == Path("/builder/cache")


def test_executor_get_user_not_implemented():
    executor = MockExecutorWithError()
    with pytest.raises(NotImplementedError):
        executor.get_user()


def test_executor_get_group_not_implemented():
    executor = MockExecutorWithError()
    with pytest.raises(NotImplementedError):
        executor.get_group()


def test_executor_get_placeholders():
    executor = MockExecutor()
    placeholders = executor.get_placeholders()

    assert placeholders["@BUILDER_DIR@"] == Path("/builder")
    assert placeholders["@BUILD_DIR@"] == Path("/builder/build")
    assert placeholders["@PLUGINS_DIR@"] == Path("/builder/plugins")
    assert placeholders["@DISTFILES_DIR@"] == Path("/builder/distfiles")


def test_executor_replace_placeholders():
    executor = MockExecutor()
    s = "@BUILDER_DIR@/@BUILD_DIR@"
    replaced_s = executor.replace_placeholders(s)

    assert replaced_s == "/builder//builder/build"


def test_executor_error():
    with pytest.raises(ExecutorError) as exc_info:
        raise ExecutorError("Test error")

    assert str(exc_info.value) == "Test error"
    assert isinstance(exc_info.value, QubesBuilderError)


# common tests


@pytest.fixture(params=["container", "local", "qubes"])
def executor(request):
    if request.param == "container":
        executor = ContainerExecutor(
            "docker", "fedora:latest", user="root", group="root"
        )
        yield executor
    elif request.param == "local":
        executor = LocalExecutor()
        yield executor
    elif request.param == "qubes":
        if not os.path.exists("/var/run/qubes/this-is-appvm"):
            pytest.skip("Qubes Admin VM is required!")
        executor = LinuxQubesExecutor(
            os.environ.get("QUBES_EXECUTOR_DISPVM", "builder-dvm")
        )
        yield executor
    else:
        assert False, f"Invalid param {request.param}"


def test_simple(executor):
    with tempfile.TemporaryDirectory() as temp_dir:
        # Create a local file with some content
        hello = Path(temp_dir) / "hello.md"
        with open(hello, "w") as f:
            f.write("Hello!\n")

        # Copy-in the previously created local file
        copy_in = [(hello, executor.get_builder_dir() / "tmp")]

        # Copy-out the modified file
        copy_out = [
            (executor.get_builder_dir() / "tmp/hello.md", Path(temp_dir))
        ]
        # Command that appends a line to the file
        cmd = [f"echo It works! >> {executor.get_builder_dir()}/tmp/hello.md"]

        # Execute the command
        executor.run(cmd, copy_in, copy_out)

        # Read modified file that has been copied out from the container
        with open(hello) as f:
            data = f.read()

        # Check expected content
        assert data == "Hello!\nIt works!\n"


def test_environment(executor):
    with tempfile.TemporaryDirectory() as temp_dir:
        # Create a local file with some content
        hello = Path(temp_dir) / "hello.md"
        with open(hello, "w") as f:
            f.write("Hello!\n")

        # Copy-in the previously created local file
        copy_in = [(hello, executor.get_builder_dir() / "tmp")]

        # Copy-out the modified file
        copy_out = [
            (executor.get_builder_dir() / "tmp/hello.md", Path(temp_dir))
        ]
        # Command that appends a line to the file
        cmd = [
            f"echo ${{MY_ANSWER}} >> {executor.get_builder_dir()}/tmp/hello.md",
            f"echo ${{MY_QUESTION}} >> {executor.get_builder_dir()}/tmp/hello.md",
        ]

        # Execute the command
        executor.run(
            cmd,
            copy_in,
            copy_out,
            environment={
                "MY_ANSWER": "Hi there!",
                "MY_QUESTION": "How are you?",
            },
        )

        # Read modified file that has been copied out from the container
        with open(hello) as f:
            data = f.read()

        # Check expected content
        assert data == "Hello!\nHi there!\nHow are you?\n"


def test_run_error(executor):
    # Command that fails
    cmd = ["false"]

    # Execute the command
    with pytest.raises(ExecutorError) as exc_info:
        executor.run(cmd, [], [])

    assert "Failed to run" in str(exc_info.value)


def test_copy_in_error(executor):
    # No-op command
    cmd = ["true"]

    # Execute the command
    with pytest.raises(ExecutorError) as exc_info:
        copy_in = [(Path("/no/such/file"), Path("/tmp"))]
        executor.run(cmd, copy_in, [])

    assert "Failed to copy-in" in str(exc_info.value)


def test_copy_out_error(executor):
    # No-op command
    cmd = ["true"]

    # Execute the command
    with pytest.raises(ExecutorError) as exc_info:
        copy_out = [(Path("/no/such/file"), Path("/tmp"))]
        executor.run(cmd, [], copy_out)

    assert "Failed to copy-out" in str(exc_info.value)


def test_copy_out_error_ignored(executor):
    # No-op command
    cmd = ["true"]

    # Execute the command
    copy_out = [(Path("/no/such/file_ignore"), Path("/tmp"))]
    patterns = ["_ignore"]
    executor.run(cmd, [], copy_out, no_fail_copy_out_allowed_patterns=patterns)


# executor specific tests


def test_container_unknown_client_type():
    with pytest.raises(ExecutorError) as e:
        ContainerExecutor("toto", "fedora:latest")
    assert "Unknown container client 'toto'" in str(e.value)


def test_container_executor_get_user_get_group():
    executor = ContainerExecutor(
        "docker", "fedora:latest", user="titi", group="toto"
    )
    assert executor.get_user() == "titi"
    assert executor.get_group() == "toto"


def test_container_not_running():
    executor = ContainerExecutor(
        "docker", "fedora:latest", base_url="tcp://127.0.0.1:1234"
    )
    cmd = ["true"]
    with pytest.raises(ExecutorError) as e:
        executor.run(cmd, [], [])
    msg = "Cannot connect to container client."
    assert str(e.value) == msg


def test_container_unknown_image():
    executor = ContainerExecutor("docker", "fedora-unknown:latest")
    cmd = ["true"]
    with pytest.raises(ExecutorError) as e:
        executor.run(cmd, [], [])
    msg = "Cannot find fedora-unknown:latest."
    assert str(e.value) == msg


def test_container_clean_on_error():
    executor = ContainerExecutor(
        "docker", "fedora:latest", user="root", group="root"
    )
    cmd = "this_command_does_not_exist"
    with pytest.raises(ExecutorError) as e:
        executor.run([cmd])

    containerid = e.value.kwargs.get("name", None)
    assert containerid

    with executor.get_client() as client:
        assert containerid not in [
            c.id for c in client.containers.list(all=True)
        ]


def test_container_on_error_noclean():
    executor = ContainerExecutor(
        "docker",
        "fedora:latest",
        user="root",
        group="root",
        clean_on_error=False,
    )
    cmd = "this_command_does_not_exist"
    with pytest.raises(ExecutorError) as e:
        executor.run([cmd])

    containerid = e.value.kwargs.get("name", None)
    assert containerid

    with executor.get_client() as client:
        container = client.containers.get(containerid)

    assert container is not None
    executor.cleanup()


def test_local_clean_on_error():
    executor = LocalExecutor()
    cmd = "this_command_does_not_exist"
    with pytest.raises(ExecutorError):
        executor.run([cmd])

    assert not executor._temporary_dir.exists()


def test_local_on_error_noclean():
    executor = LocalExecutor(clean_on_error=False)
    cmd = "this_command_does_not_exist"
    with pytest.raises(ExecutorError):
        executor.run([cmd])

    assert executor._temporary_dir.exists()
    executor.cleanup()


def test_qubes_clean_on_error():
    executor = LinuxQubesExecutor(
        os.environ.get("QUBES_EXECUTOR_DISPVM", "builder-dvm")
    )
    cmd = "this_command_does_not_exist"
    with pytest.raises(ExecutorError) as e:
        executor.run([cmd])

    dispvm = e.value.kwargs.get("name", None)
    assert dispvm

    with pytest.raises(subprocess.CalledProcessError):
        subprocess.run(
            ["qvm-run-vm", "--", dispvm, "true"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            check=True,
        )


def test_qubes_on_error_noclean():
    executor = LinuxQubesExecutor(
        os.environ.get("QUBES_EXECUTOR_DISPVM", "builder-dvm"),
        clean_on_error=False,
    )

    with pytest.raises(ExecutorError) as e:
        executor.run(["this_command_does_not_exist"])

    dispvm = e.value.kwargs.get("name", None)
    assert dispvm

    qubes = subprocess.run(
        ["qrexec-client-vm", "--", dispvm, "admin.vm.List"],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        check=True,
    ).stdout

    assert f"{dispvm} class=DispVM state=Running" in qubes

    subprocess.run(
        ["qvm-run-vm", "--", dispvm, "true"],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        check=True,
    )

    executor.cleanup()


def test_qubes_command_helpers():
    assert encode_for_vmexec("A b") == "A-20b"
    assert encode_for_vmexec("a-b") == "a--b"
    assert quote_list(["echo", "hello world"]) == "echo 'hello world'"
    assert quote_and_list([["echo", "a"], ["echo", "b"]]) == "echo a && echo b"
    assert build_run_cmd("builder-dvm", ["echo", "ok"]) == [
        "/usr/bin/qvm-run-vm",
        "--",
        "builder-dvm",
        "echo ok",
    ]
    assert build_run_cmd_and_list(
        "builder-dvm", [["echo", "a"], ["echo", "b"]]
    ) == ["/usr/bin/qvm-run-vm", "--", "builder-dvm", "echo a && echo b"]


def test_qubes_copy_out_extra_entries():
    executor = LinuxQubesExecutor(
        os.environ.get("QUBES_EXECUTOR_DISPVM", "builder-dvm")
    )
    builder_dir = executor.get_builder_dir()
    service = "/usr/local/etc/qubes-rpc/qubesbuilder.FileCopyOut"
    with tempfile.TemporaryDirectory() as temp_dir:
        dst = Path(temp_dir) / "dst"
        (dst / "toto").mkdir(parents=True)
        (dst / "toto/clean").write_text("clean\n")
        # Emulate a compromised dispvm sending another entry
        agent = Path(temp_dir) / "copy-out-extra-entry"
        agent.write_text(
            "#!/bin/sh\n"
            f"exec /usr/lib/qubes/qfile-agent {builder_dir}/titi {builder_dir}/toto\n"
        )
        cmd = [
            f"mkdir -p {builder_dir}/titi {builder_dir}/toto",
            f"echo evil > {builder_dir}/toto/evil",
            f"sudo install -m 0755 {builder_dir}/{agent.name} {service}",
            f"if [ -x /usr/sbin/restorecon ]; then sudo restorecon {service}; fi",
        ]
        with pytest.raises(ExecutorError, match="expected only 'titi'"):
            executor.run(
                cmd,
                copy_in=[(agent, builder_dir)],
                copy_out=[(builder_dir / "titi", dst)],
            )
        assert os.listdir(dst) == ["toto"]
        assert os.listdir(dst / "toto") == ["clean"]


def test_copy_out_replace(executor):
    with tempfile.TemporaryDirectory() as temp_dir:
        dst = Path(temp_dir)
        (dst / "titi").mkdir()
        (dst / "titi/stale").write_text("stale\n")
        builder_dir = executor.get_builder_dir()
        cmd = [
            f"mkdir -p {builder_dir}/titi",
            f"echo new > {builder_dir}/titi/new",
        ]
        executor.run(cmd, copy_out=[(builder_dir / "titi", dst)])
        assert os.listdir(dst) == ["titi"]
        assert os.listdir(dst / "titi") == ["new"]


def test_copy_out_symlinks(executor):
    builder_dir = executor.get_builder_dir()
    with tempfile.TemporaryDirectory() as temp_dir:
        dst = Path(temp_dir)
        cmd = [
            f"mkdir -p {builder_dir}/titi/sub",
            f"echo titi > {builder_dir}/titi/file",
            f"ln -s file {builder_dir}/titi/link",
            f"ln -s .. {builder_dir}/titi/sub/up",
        ]
        executor.run(cmd, copy_out=[(builder_dir / "titi", dst)])
        assert os.readlink(dst / "titi/link") == "file"
        assert os.readlink(dst / "titi/sub/up") == ".."


@pytest.mark.parametrize(
    "link, target",
    [
        ("titi/link", "/etc/passwd"),
        ("titi/link", "../toto"),
        ("titi/link", "../../outside"),
        ("titi/link", "sub/up/.."),
        ("titi", "toto"),
    ],
)
def test_copy_out_invalid_symlinks(executor, link, target):
    if isinstance(executor, LocalExecutor):
        pytest.skip("Local executor keeps symlinks as they are")
    builder_dir = executor.get_builder_dir()
    with tempfile.TemporaryDirectory() as temp_dir:
        cmd = [f"mkdir -p {builder_dir}/toto"]
        if link != "titi":
            cmd += [
                f"mkdir -p {builder_dir}/titi/sub",
                f"ln -s .. {builder_dir}/titi/sub/up",
            ]
        cmd += [f"ln -s {target} {builder_dir}/{link}"]
        with pytest.raises(ExecutorError):
            executor.run(cmd, copy_out=[(builder_dir / "titi", Path(temp_dir))])
        assert os.listdir(temp_dir) == []
