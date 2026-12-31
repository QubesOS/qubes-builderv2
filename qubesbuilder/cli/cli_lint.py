# SPDX-License-Identifier: GPL-3.0-or-later
"""Offline checks for builder configuration files."""

import re
from difflib import get_close_matches
from pathlib import Path

import click
import yaml

from qubesbuilder.common import STAGES, VerificationMode
from qubesbuilder.config import Config, QUBES_RELEASE_RE
from qubesbuilder.distribution import QubesDistribution
from qubesbuilder.exc import ConfigError, QubesBuilderError
from qubesbuilder.template import QubesTemplate

BOOLEAN = {
    "verbose",
    "debug",
    "force-fetch",
    "skip-git-fetch",
    "skip-files-fetch",
    "fetch-versions-only",
    "increment-devel-versions",
    "git-run-inplace",
    "automatic-upload-on-publish",
    "template-root-with-partitions",
    "reuse-fetched-source",
    "force-template-prep",
}
MAPPINGS = {
    "cache",
    "executor",
    "git",
    "github",
    "iso",
    "list-deps",
    "mirrors",
    "repository-publish",
    "repository-upload-remote-host",
    "self-upgrade",
    "sign-key",
    "use-qubes-repo",
}
INSECURE = VerificationMode.Insecure.value
SIGNED = VerificationMode.SignedCommit.value
STRING_LISTS = {"include", "key-dirs", "plugins-dirs", INSECURE, SIGNED}
SECTIONS = {"components", "distributions", "templates", "stages", "plugins"}
KNOWN = (
    BOOLEAN
    | MAPPINGS
    | STRING_LISTS
    | SECTIONS
    | {"+" + k for k in SECTIONS}
    | {
        "artifacts-dir",
        "backend-vmm",
        "gpg-client",
        "min-age-days",
        "min-distinct-maintainers",
        "qubes-release",
        "template-root-size",
        "timeout",
    }
)
EXECUTORS = {"docker", "podman", "local", "qubes", "windows", "windows-ssh"}


def suggestion(name, choices):
    matches = get_close_matches(name, choices, n=1, cutoff=0.7)
    return f". Did you mean {matches[0]!r}?" if matches else ""


def string_list(value):
    return isinstance(value, list) and all(isinstance(v, str) for v in value)


class LintLoader(yaml.SafeLoader):
    """Keep source locations while validating a single YAML document."""

    def __init__(self, stream):
        super().__init__(stream)
        self.locations = {}
        self.errors = []

    def construct_object(self, node, deep=False):
        result = super().construct_object(node, deep)
        # Keep marks outside the data passed to Builder's merge logic.
        if isinstance(node, yaml.MappingNode):
            for key, _ in node.value:
                if isinstance(key, yaml.ScalarNode):
                    self.locations[id(result), key.value] = (
                        key.start_mark.line + 1
                    )
        elif isinstance(node, yaml.SequenceNode):
            for index, item in enumerate(node.value):
                self.locations[id(result), index] = item.start_mark.line + 1
        return result

    def compose_mapping_node(self, anchor):
        # Check explicit keys before PyYAML expands << merges.
        node = super().compose_mapping_node(anchor)
        seen = set()
        for key, _ in node.value:
            if not isinstance(key, yaml.ScalarNode):
                continue
            identity = (key.tag, key.value)
            if identity in seen:
                self.errors.append(
                    f"Duplicate key {key.value!r} {key.start_mark}"
                )
            seen.add(identity)
        return node


class Checker:
    def __init__(self):
        self.errors = []
        self.warnings = []
        self.sources = {}
        self.locations = {}
        self.path = Path("<command line>")

    def read(self, path: Path):
        with path.open() as stream:
            loader = LintLoader(stream)
            try:
                data = loader.get_single_data()
            except yaml.YAMLError as exc:
                raise ConfigError(str(exc)) from exc
            finally:
                loader.dispose()
        self.errors.extend(loader.errors)
        self.locations = loader.locations
        self.path = path
        if not isinstance(data, dict):
            raise ConfigError(f"{path}: expected a mapping")
        self.document(data)
        return data

    def location(self, container, key):
        line = self.locations.get((id(container), key))
        return f"{self.path}, line {line}" if line else str(self.path)

    def document(self, data):
        for key, value in list(data.items()):
            where = self.location(data, key)
            if not isinstance(key, str):
                self.errors.append(f"{where}: expected a string key")
                del data[key]
                continue
            self.sources.setdefault(key, where)
            if key not in KNOWN:
                self.warnings.append(
                    f"{where}: unknown key {key!r}" + suggestion(key, KNOWN)
                )
            elif key in BOOLEAN and not isinstance(value, bool):
                self.errors.append(f"{where}: {key} must be a boolean")
            elif key in STRING_LISTS and not string_list(value):
                self.errors.append(f"{where}: {key} must be a list of strings")
                data[key] = []
            elif key in MAPPINGS and not isinstance(value, dict):
                self.errors.append(f"{where}: {key} must be a mapping")
                data[key] = {}
            elif key == "executor":
                self.executor(value)
            elif key in SECTIONS or key.startswith("+"):
                # Only pass well-formed entries on to Builder's +key merge.
                data[key] = self.entries(key.lstrip("+"), value, where)
            elif (
                key == "qubes-release"
                and value != "devel"
                and not (
                    isinstance(value, str) and QUBES_RELEASE_RE.fullmatch(value)
                )
            ):
                self.errors.append(f"{where}: invalid qubes-release {value!r}")
            elif key in (
                "artifacts-dir",
                "backend-vmm",
                "gpg-client",
                "template-root-size",
            ) and not isinstance(value, str):
                self.errors.append(f"{where}: {key} must be a string")
            elif key in ("timeout", "min-age-days", "min-distinct-maintainers"):
                self.number(key, value, where)

    def number(self, key, value, where):
        minimum = 0 if key == "min-age-days" else 1
        if type(value) is not int or value < minimum:
            self.errors.append(
                f"{where}: {key} must be an integer >= {minimum}"
            )

    def executor(self, executor):
        for key, value in executor.items():
            where = self.location(executor, key)
            if key == "type" and (
                not isinstance(value, str) or value not in EXECUTORS
            ):
                self.errors.append(
                    f"{where}: unknown executor type {value!r}"
                    + suggestion(str(value), EXECUTORS)
                )
            if key not in ("type", "options"):
                self.warnings.append(
                    f"{where}: unknown executor key {key!r}"
                    + suggestion(str(key), ["type", "options"])
                )
            if key == "options" and not isinstance(value, dict):
                self.errors.append(
                    f"{where}: executor options must be a mapping"
                )

    def entries(self, section, values, where):
        if not isinstance(values, list):
            self.errors.append(f"{where}: {section} must be a list")
            return []
        result = []
        seen = set()
        for index, item in enumerate(values):
            source = self.location(values, index)
            fields: dict
            if isinstance(item, str) and section != "templates":
                name, fields = item, {}
            elif isinstance(item, dict) and len(item) == 1:
                name, fields = next(iter(item.items()))
            else:
                self.errors.append(
                    f"{source}: expected one {section[:-1]} per {section} entry"
                )
                continue
            if (
                not isinstance(name, str)
                or not name
                or not isinstance(fields, dict)
            ):
                self.errors.append(
                    f"{source}: invalid {section} entry {name!r}"
                )
                continue
            if name in seen and section in (
                "components",
                "templates",
                "distributions",
            ):
                self.errors.append(
                    f"{source}: duplicate {section[:-1]} name {name!r}"
                )
            seen.add(name)
            self.sources.setdefault((section, name), source)
            result.append(item)
            if section == "templates":
                self.template_fields(name, fields)
            elif section == "stages":
                self.stage(name, fields, source)
            elif section in ("components", "distributions"):
                self.overrides(fields)
                if section == "components":
                    for key, value in fields.items():
                        if isinstance(key, str) and key.split("-", 1)[0] in (
                            "host",
                            "vm",
                        ):
                            if isinstance(value, dict):
                                self.overrides(value)
                            else:
                                self.errors.append(
                                    f"{source}: {key} must be a mapping"
                                )
        return result

    def stage(self, name, fields, source):
        stages = [*STAGES, "init-cache", "list-deps"]
        if name not in stages:
            self.warnings.append(
                f"{source}: unknown stage {name!r}" + suggestion(name, stages)
            )
        if "executor" in fields:
            if isinstance(fields["executor"], dict):
                self.executor(fields["executor"])
            else:
                self.errors.append(f"{source}: executor must be a mapping")

    def overrides(self, fields):
        for key, value in fields.items():
            where = self.location(fields, key)
            if key == "stages":
                self.entries("stages", value, where)
            elif key in ("timeout", "min-distinct-maintainers"):
                self.number(key, value, where)
            elif key in (
                "packages",
                "plugin",
                "fetch-versions-only",
            ) and not isinstance(value, bool):
                self.errors.append(f"{where}: {key} must be a boolean")

    def template_fields(self, name, desc):
        for key, value in desc.items():
            where = self.location(desc, key)
            if key in ("dist", "flavor"):
                valid = isinstance(value, str)
            elif key == "timeout":
                self.number(key, value, where)
                continue
            elif key == "options":
                valid = string_list(value)
            else:
                self.errors.append(
                    f"{where}: {name}: unknown template key {key!r}"
                    + suggestion(
                        str(key), ["dist", "flavor", "timeout", "options"]
                    )
                )
                continue
            if not valid:
                self.errors.append(
                    f"{where}: {name}: invalid value for {key!r}"
                )

    def effective(self, config):
        insecure = set(config.get(INSECURE, []))
        signed = set(config.get(SIGNED, []))
        for name in sorted(insecure & signed):
            self.warnings.append(
                f"{self.sources.get(INSECURE, self.path)}: conflicting verification settings for {name!r}"
            )
        for section in ("components", "distributions", "templates"):
            for item in config.get(section, []):
                name = next(iter(item)) if isinstance(item, dict) else item
                where = self.sources.get((section, name), self.path)
                fields = item[name] if isinstance(item, dict) else {}
                try:
                    if section == "components":
                        config.get_component_from_dict_or_string(item)
                        mode = fields.get("verification-mode")
                        if mode and (
                            (name in insecure and mode != INSECURE)
                            or (name in signed and mode != SIGNED)
                        ):
                            self.warnings.append(
                                f"{where}: {name}: verification-mode overrides "
                                "global verification settings"
                            )
                    elif section == "distributions":
                        QubesDistribution(name, **fields)
                    elif not isinstance(item, dict):
                        raise ConfigError("expected a template mapping")
                    elif isinstance(fields.get("dist", ""), str):
                        # Invalid field types were reported in the source file.
                        check_template(QubesTemplate(item))
                except (QubesBuilderError, ValueError, TypeError) as exc:
                    self.errors.append(f"{where}: {name}: {exc}")


def check_template(template: QubesTemplate):
    # Only infer fields from conventional names. Custom names and
    # derivatives such as Whonix have their own versioning schemes.
    match = re.fullmatch(
        r"(debian|fedora|centos-stream)-(\d+)(?:-(.+))?", template.name
    )
    if not match:
        return
    family, version, suffix = match.groups()
    dist = template.distribution
    if (family, version) != (dist.fullname, dist.version):
        raise ConfigError(
            f"{template.name}: dist {dist.name!r} is {dist.fullname}-{dist.version}"
        )
    if suffix in ("xfce", "minimal", "gnome"):
        # Fedora's default desktop is GNOME.
        if family == "fedora" and suffix == "gnome" and not template.flavor:
            return
        if template.flavor != suffix:
            raise ConfigError(
                f"{template.name}: expected flavor {suffix!r}, "
                f"got {template.flavor!r}"
            )


@click.command()
@click.option("--strict", is_flag=True, help="Treat warnings as errors.")
@click.pass_obj
def lint(args, strict):
    """Check the entire builder configuration without fetching or building."""
    path, options = args
    checker = Checker()
    try:
        checker.document(options)
        config = Config(path, options, reader=checker.read)
        checker.effective(config)
    except (ConfigError, OSError) as exc:
        checker.errors.append(str(exc))
    # Several overrides can reference the same YAML anchor.
    warnings = list(dict.fromkeys(checker.warnings))
    errors = list(dict.fromkeys(checker.errors))
    for warning in warnings:
        click.echo(f"warning: {warning}", err=True)
    for error in errors:
        click.echo(f"error: {error}", err=True)
    if errors or (strict and warnings):
        raise click.ClickException(
            f"{len(errors)} errors, {len(warnings)} warnings"
        )
