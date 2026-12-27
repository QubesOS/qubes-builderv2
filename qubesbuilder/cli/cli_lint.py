# SPDX-License-Identifier: GPL-3.0-or-later
"""Offline checks for builder configuration files."""

import re
from pathlib import Path

import click
import yaml

from qubesbuilder.cli.cli_base import ContextObj
from qubesbuilder.config import Config
from qubesbuilder.exc import ConfigError
from qubesbuilder.template import QubesTemplate


class LintLoader(yaml.SafeLoader):
    def compose_mapping_node(self, anchor):
        # Check explicit keys before PyYAML expands << merges. Overriding
        # an inherited key is valid, including in an anchored mapping.
        node = super().compose_mapping_node(anchor)
        seen = set()
        for key, _ in node.value:
            if not isinstance(key, yaml.ScalarNode):
                continue
            identity = (key.tag, key.value)
            if identity in seen:
                raise ConfigError(
                    f"Duplicate key {key.value!r} {key.start_mark}"
                )
            seen.add(identity)
        return node


class LintConfig(Config):
    @staticmethod
    def _read_config(conf_file: Path):
        with conf_file.open() as stream:
            try:
                conf = yaml.load(stream, Loader=LintLoader)
            except yaml.YAMLError as exc:
                raise ConfigError(str(exc)) from exc

        if not isinstance(conf, dict):
            raise ConfigError(f"{conf_file}: expected a mapping")
        includes = conf.get("include", [])
        if not isinstance(includes, list) or not all(
            isinstance(path, str) for path in includes
        ):
            raise ConfigError(f"{conf_file}: include must be a list of paths")
        for key in ("templates", "+templates"):
            entries = conf.get(key, [])
            if not isinstance(entries, list):
                raise ConfigError(f"{conf_file}: {key} must be a list")
            for entry in entries:
                if not isinstance(entry, dict) or len(entry) != 1:
                    raise ConfigError(
                        f"{conf_file}: expected one template per {key} entry"
                    )
                name, desc = next(iter(entry.items()))
                if not isinstance(name, str) or not isinstance(desc, dict):
                    raise ConfigError(f"{conf_file}: invalid template {name!r}")
                check_fields(conf_file, name, desc)
        return conf


def check_fields(path: Path, name: str, desc: dict):
    # A +templates entry may supply only part of the description.
    for field, value in desc.items():
        if field in ("dist", "flavor"):
            valid = isinstance(value, str)
        elif field == "timeout":
            valid = isinstance(value, int) and not isinstance(value, bool)
        elif field == "options":
            valid = isinstance(value, list) and all(
                isinstance(option, str) for option in value
            )
        else:
            raise ConfigError(f"{path}: {name}: unknown template key {field!r}")
        if not valid:
            raise ConfigError(f"{path}: {name}: invalid value for {field!r}")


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
@click.pass_obj
def lint(obj: ContextObj):
    """Check the entire builder configuration without fetching or building."""
    obj.config.get_components()
    obj.config.get_distributions()
    for template in obj.config.get_templates():
        check_template(template)
