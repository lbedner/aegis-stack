"""
Validation utilities for CLI commands.

This module provides reusable validation functions used across multiple
CLI commands to reduce code duplication.
"""

from pathlib import Path

import typer

from ..core.component_utils import split_bracket_list
from ..core.copier_manager import is_copier_project
from ..core.post_gen_tasks import stack_holds_sqlite
from ..i18n import t
from . import brand


def validate_copier_project(target_path: Path, command_name: str) -> None:
    """
    Validate that a project was generated with Copier.

    Args:
        target_path: Path to the project directory
        command_name: Name of the command for error messages

    Raises:
        typer.Exit: If project is not a Copier project
    """
    if not is_copier_project(target_path):
        brand.error(t("shared.not_copier_project", path=target_path), err=True)
        from ..constants import Messages

        typer.echo(
            f"   {Messages.copier_only_command(command_name)}",
            err=True,
        )
        typer.echo(
            f"   {t('shared.regenerate_hint')}",
            err=True,
        )
        raise typer.Exit(1)


def validate_git_repository(target_path: Path) -> None:
    """
    Validate that a project is in a git repository.

    Args:
        target_path: Path to the project directory

    Raises:
        typer.Exit: If project is not in a git repository
    """
    git_dir = target_path / ".git"
    if not git_dir.exists():
        brand.error(f"\n{t('shared.git_not_initialized')}", err=True)
        typer.echo(f"   {t('shared.git_required')}", err=True)
        typer.echo(f"   {t('shared.git_init_hint')}", err=True)
        typer.echo(f"   {t('shared.git_manual_init')}", err=True)
        raise typer.Exit(1)


def validate_database_is_free(target_path: Path) -> None:
    """
    Validate that the running stack does not hold the project's SQLite file.

    Called before a command that migrates writes anything: the migration
    would be refused with every file in place.

    Args:
        target_path: Path to the project directory

    Raises:
        typer.Exit: If the stack holds it
    """
    if stack_holds_sqlite(target_path):
        brand.error(t("postgen.db_in_use"), err=True)
        raise typer.Exit(1)


def parse_comma_separated_list(value: str, item_type: str = "item") -> list[str]:
    """
    Parse and validate a comma-separated list.

    Args:
        value: Comma-separated string to parse
        item_type: Type name for error messages (e.g., "component", "service")

    Returns:
        List of parsed items

    Raises:
        typer.Exit: If empty item names are found
    """
    items = split_bracket_list(value)

    if any(not item for item in items):
        if item_type == "component":
            brand.error(t("shared.empty_component"), err=True)
        elif item_type == "service":
            brand.error(t("shared.empty_service"), err=True)
        else:
            brand.error(f"Empty {item_type} name is not allowed", err=True)
        raise typer.Exit(1)

    return [item for item in items if item]
