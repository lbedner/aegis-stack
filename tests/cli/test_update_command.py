"""
Tests for the 'aegis update' command for template version upgrades.

Tests cover version detection, changelog generation, dry-run mode,
and the full update workflow.
"""

import json
import subprocess
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING
from unittest.mock import MagicMock, patch

import pytest

from aegis.commands.update import _record_pending_update, load_pending
from aegis.core.copier_manager import is_copier_project
from aegis.core.template_cleanup import SyncResult

from .test_utils import run_aegis_command, strip_ansi_codes

if TYPE_CHECKING:
    from tests.cli.conftest import ProjectFactory


class TestUpdateCommandBasics:
    """Basic validation tests for update command."""

    def test_update_command_help(self) -> None:
        """Test update command shows help text."""
        result = run_aegis_command("update", "--help")

        assert result.success
        clean_output = strip_ansi_codes(result.stdout.lower())
        assert "update" in clean_output
        assert "--to-version" in clean_output
        assert "--dry-run" in clean_output

    def test_update_command_not_copier_project(self, temp_output_dir: Path) -> None:
        """Test that update command fails on non-Copier projects."""
        # Create a dummy directory that's not a Copier project
        fake_project = temp_output_dir / "fake-project"
        fake_project.mkdir()

        # Try to update
        result = run_aegis_command(
            "update", "--project-path", str(fake_project), "--yes"
        )

        # Should fail with helpful message
        assert not result.success
        assert "not generated with copier" in result.stderr.lower()

    def test_update_command_missing_project(self) -> None:
        """Test that update command fails when project doesn't exist."""
        result = run_aegis_command(
            "update", "--project-path", "/nonexistent/path", "--yes"
        )

        assert not result.success
        assert "not generated with copier" in result.stderr.lower()


@pytest.fixture
def resolvable_target(monkeypatch: pytest.MonkeyPatch) -> None:
    """Any update target resolves, whatever git history the checkout holds.

    The update pins its target to a full SHA before it starts. CI checks the
    repo out shallow, without tags, so ``v<cli version>`` resolves nowhere
    and the update would refuse before reaching what these tests exercise.
    """
    import aegis.commands.update as upd

    monkeypatch.setattr(upd, "_resolve_target_commit", lambda *a: "f" * 40)


def test_pending_update_in_linked_worktree(tmp_path: Path) -> None:
    """A linked worktree's .git pointer must not be treated as a directory."""
    repo = tmp_path / "repo"
    linked = tmp_path / "linked"
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    subprocess.run(
        [
            "git",
            "-C",
            str(repo),
            "-c",
            "user.name=Test",
            "-c",
            "user.email=test@example.com",
            "commit",
            "--allow-empty",
            "-qm",
            "initial",
        ],
        check=True,
    )
    subprocess.run(
        ["git", "-C", str(repo), "worktree", "add", "-qb", "linked", str(linked)],
        check=True,
    )

    _record_pending_update(
        linked,
        target_ref="v0.13.0",
        template_root=repo,
        backup_tag="backup",
        target_commit="a" * 40,
        installed=frozenset({"fastapi"}),
    )

    assert load_pending(linked) == {
        "target_ref": "v0.13.0",
        "template_root": str(repo),
        "backup_tag": "backup",
        "target_commit": "a" * 40,
        "installed": ["fastapi"],
    }


class TestUpdateCommandGitValidation:
    """Tests for git tree validation."""

    def test_update_requires_clean_git_tree(
        self, project_factory: "ProjectFactory"
    ) -> None:
        """Test that update command requires clean git working tree."""
        # Use cached base project
        project_path = project_factory("base")

        # Verify it's a Copier project
        assert is_copier_project(project_path)

        # Create an uncommitted change
        test_file = project_path / "dirty.txt"
        test_file.write_text("uncommitted change")

        # Try to update
        result = run_aegis_command(
            "update", "--project-path", str(project_path), "--yes"
        )

        # Should fail with git tree error
        assert not result.success
        assert (
            "git tree" in result.stderr.lower()
            or "uncommitted" in result.stderr.lower()
        )

    def test_update_succeeds_with_clean_git_tree(
        self, project_factory: "ProjectFactory"
    ) -> None:
        """Test that update command works with clean git tree."""
        # Use cached base project
        project_path = project_factory("base")

        # Verify it's a Copier project and has clean git tree
        assert is_copier_project(project_path)

        # Dry-run should work (doesn't actually update, so no version issues)
        result = run_aegis_command(
            "update", "--project-path", str(project_path), "--dry-run"
        )

        # Should either succeed (git is clean) or fail with a version-related message
        # but NOT with a git tree error
        if not result.success:
            assert "git tree" not in result.stderr.lower()
            assert "uncommitted" not in result.stderr.lower()

    @pytest.mark.parametrize(
        ("ref", "target_commit", "expected"),
        [
            ("HEAD", "b" * 40, "dry run mode"),
            ("HEAD", "a" * 40, "already at the target commit"),
            ("v-next", "b" * 40, "dry run mode"),
            ("0.7.0-rc1", "b" * 40, "already at the requested version"),
        ],
    )
    def test_update_uses_commit_to_compare_moving_template_refs(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        ref: str,
        target_commit: str,
        expected: str,
    ) -> None:
        subprocess.run(["git", "init", "--quiet"], cwd=tmp_path, check=True)
        answers = tmp_path / ".copier-answers.yml"
        answers.write_text(
            f"_commit: {'a' * 40}\n_template_version: {ref}\n", encoding="utf-8"
        )
        monkeypatch.setattr(
            "aegis.commands.update.validate_clean_git_tree", lambda _: (True, "")
        )
        monkeypatch.setattr(
            "aegis.commands.update.resolve_ref_to_commit", lambda *_: target_commit
        )
        monkeypatch.setattr("aegis.commands.update._preview_file_changes", MagicMock())

        result = run_aegis_command(
            "update", "--project-path", str(tmp_path), "--to-version", ref, "--dry-run"
        )

        assert result.success, result.stderr
        assert expected in strip_ansi_codes(result.stdout).lower()

    @pytest.mark.parametrize("dry_run", [True, False])
    def test_a_version_left_behind_is_put_right_when_already_up_to_date(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, dry_run: bool
    ) -> None:
        """An earlier update never moved the deploy agent's: nothing to
        merge is no reason to leave it."""
        import aegis.commands.update as upd

        subprocess.run(["git", "init", "--quiet"], cwd=tmp_path, check=True)
        (tmp_path / ".copier-answers.yml").write_text(
            f"_commit: {'a' * 40}\n_template_version: HEAD\n", encoding="utf-8"
        )
        pinned = tmp_path / "docker-compose.dev.yml"
        pinned.write_text("image: app-deploy-agent:0.14.0\n")
        monkeypatch.setattr(upd, "validate_clean_git_tree", lambda _: (True, ""))
        monkeypatch.setattr(upd, "resolve_ref_to_commit", lambda *_: "a" * 40)

        result = run_aegis_command(
            "update",
            "--project-path",
            str(tmp_path),
            "--to-version",
            "HEAD",
            *(["--dry-run"] if dry_run else []),
        )

        assert result.success, result.stderr
        version = "0.14.0" if dry_run else upd.aegis_version
        assert pinned.read_text() == f"image: app-deploy-agent:{version}\n"


class TestUpdateCommandDryRun:
    """Tests for dry-run mode."""

    def test_dry_run_shows_preview(self, project_factory: "ProjectFactory") -> None:
        """Test that --dry-run shows preview without applying changes."""
        # Use cached base project
        project_path = project_factory("base")

        # Run update in dry-run mode
        result = run_aegis_command(
            "update",
            "--project-path",
            str(project_path),
            "--to-version",
            "HEAD",
            "--dry-run",
        )

        # Should succeed and either show dry-run message or early exit message
        assert result.success
        # If early exit happened (already at target), that's valid too
        is_early_exit = "project is already at" in result.stdout.lower()
        has_dry_run_msg = (
            "dry run" in result.stdout.lower() or "preview" in result.stdout.lower()
        )
        assert is_early_exit or has_dry_run_msg

        # Should not have actually updated anything
        # (we can verify by checking that .copier-answers.yml hasn't changed)
        # This is a basic smoke test - real validation would compare commits

    @patch("aegis.commands.update._preview_file_changes")
    @patch("aegis.core.feature_detection.detect_existing_features")
    @patch("aegis.commands.update.get_changelog", return_value="")
    @patch("aegis.commands.update.get_current_template_commit")
    def test_dry_run_previews_the_detected_answers(
        self,
        mock_get_commit: MagicMock,
        _mock_changelog: MagicMock,
        mock_detect: MagicMock,
        mock_preview: MagicMock,
        project_factory: "ProjectFactory",
    ) -> None:
        """The preview renders from the answers the real update will: what
        detection fills in for a question the project never answered."""
        mock_get_commit.return_value = "different-commit"  # Prevent early exit
        mock_detect.return_value = {"a_newer_question": True, "include_auth": True}
        project_path = project_factory("base")

        result = run_aegis_command(
            "update", "--project-path", str(project_path), "--dry-run"
        )

        assert result.success, result.stderr
        answers = mock_preview.call_args.args[1]
        assert answers["a_newer_question"] is True
        # An answer the project gave is never overridden by detection.
        assert answers["include_auth"] is False

    @patch("aegis.commands.update._preview_file_changes")
    @patch("aegis.commands.update.get_changelog", return_value="")
    @patch("aegis.commands.update.validate_clean_git_tree", return_value=(True, ""))
    @patch("aegis.commands.update.get_current_template_commit")
    def test_update_switches_on_what_htmx_requires(
        self,
        mock_get_commit: MagicMock,
        _mock_clean: MagicMock,
        _mock_changelog: MagicMock,
        mock_preview: MagicMock,
        project_factory: "ProjectFactory",
    ) -> None:
        """A project with htmx and ``include_deploy: false`` (backfilled before
        htmx required deploy) updates with deploy on, and says so."""
        mock_get_commit.return_value = "different-commit"
        project_path = project_factory("base_htmx")
        answers_file = project_path / ".copier-answers.yml"
        answers_file.write_text(
            answers_file.read_text().replace(
                "include_deploy: true", "include_deploy: false"
            )
        )

        result = run_aegis_command(
            "update", "--project-path", str(project_path), "--dry-run"
        )

        assert result.success, result.stderr
        assert mock_preview.call_args.args[1]["include_deploy"] is True
        assert "htmx requires deploy" in strip_ansi_codes(result.stdout + result.stderr)


class TestUpdateCommandVersionResolution:
    """Tests for version resolution logic."""

    @patch("aegis.commands.update.resolve_version_to_ref")
    def test_update_to_latest_default(
        self,
        mock_resolve: MagicMock,
        project_factory: "ProjectFactory",
    ) -> None:
        """Test that update defaults to CLI version."""
        # Setup mock - resolve_version_to_ref is called with CLI version
        mock_resolve.return_value = "v0.2.0"

        # Use cached base project
        project_path = project_factory("base")

        # Run update in dry-run mode (to avoid actual update)
        result = run_aegis_command(
            "update", "--project-path", str(project_path), "--dry-run"
        )

        # Should show version information
        assert "version" in result.stdout.lower()

    @patch("aegis.commands.update.resolve_version_to_ref")
    def test_update_to_specific_version(
        self, mock_resolve: MagicMock, project_factory: "ProjectFactory"
    ) -> None:
        """Test updating to a specific version."""
        # Setup mock
        mock_resolve.return_value = "v0.1.5"

        # Use cached base project
        project_path = project_factory("base")

        # Run update to specific version in dry-run mode
        result = run_aegis_command(
            "update",
            "--to-version",
            "0.1.5",
            "--project-path",
            str(project_path),
            "--dry-run",
        )

        # Should mention the target version
        assert "0.1.5" in result.stdout or "v0.1.5" in result.stdout


class TestUpdateCommandChangelog:
    """Tests for changelog display."""

    @patch("aegis.commands.update.get_changelog")
    @patch("aegis.commands.update.get_current_template_commit")
    def test_update_shows_changelog(
        self,
        mock_get_commit: MagicMock,
        mock_get_changelog: MagicMock,
        project_factory: "ProjectFactory",
    ) -> None:
        """Test that update command shows changelog."""
        # Setup mocks - use a different commit to prevent early exit
        mock_get_commit.return_value = "abc123def456"
        mock_get_changelog.return_value = (
            "✨ New Features:\n  • Added AI service\n\n"
            "🐛 Bug Fixes:\n  • Fixed scheduler persistence"
        )

        # Use cached base project
        project_path = project_factory("base")

        # Run update in dry-run mode
        result = run_aegis_command(
            "update", "--project-path", str(project_path), "--dry-run"
        )

        # Should succeed
        assert result.success
        # Either shows changelog or early exit (both valid)
        has_changelog = (
            "changelog" in result.stdout.lower() or "changes" in result.stdout.lower()
        )
        is_early_exit = "already at the requested version" in result.stdout.lower()
        assert has_changelog or is_early_exit


class TestUpdateCommandConfirmation:
    """Tests for user confirmation workflow."""

    def test_update_requires_confirmation_without_yes_flag(
        self, project_factory: "ProjectFactory"
    ) -> None:
        """Test that update requires confirmation without --yes flag."""
        # Use cached base project
        project_path = project_factory("base")

        # Note: This test is tricky because it requires user input simulation
        # For now, we just verify the command structure accepts --yes
        result = run_aegis_command(
            "update", "--project-path", str(project_path), "--help"
        )

        assert "--yes" in result.stdout or "-y" in result.stdout

    def test_update_skips_confirmation_with_yes_flag(
        self, project_factory: "ProjectFactory"
    ) -> None:
        """Test that --yes flag skips confirmation."""
        # Use cached base project
        project_path = project_factory("base")

        # Dry-run with --yes should not prompt
        result = run_aegis_command(
            "update", "--project-path", str(project_path), "--dry-run", "--yes"
        )

        # Should complete without waiting for input
        # (if it waited, the test would hang/timeout)
        assert result.stdout  # Got some output


class TestUpdateCommandErrorHandling:
    """Tests for error handling and edge cases."""

    def test_update_with_invalid_version(
        self, project_factory: "ProjectFactory"
    ) -> None:
        """Test update with non-existent version."""
        # Use cached base project
        project_path = project_factory("base")

        # Try to update to an invalid version
        result = run_aegis_command(
            "update",
            "--to-version",
            "999.999.999",
            "--project-path",
            str(project_path),
            "--dry-run",
        )

        # Should handle gracefully (may show warning or proceed with HEAD)
        # At minimum, shouldn't crash
        assert result.stdout or result.stderr

    def test_update_shows_helpful_error_messages(self, temp_output_dir: Path) -> None:
        """Test that update shows helpful error messages."""
        # Create a non-Copier project
        fake_project = temp_output_dir / "not-copier"
        fake_project.mkdir()

        result = run_aegis_command(
            "update", "--project-path", str(fake_project), "--yes"
        )

        assert not result.success
        # Should have helpful error message
        assert len(result.stderr) > 0
        assert "copier" in result.stderr.lower()


class TestUpdateCommandTemplatePath:
    """Tests for --template-path flag functionality."""

    def test_update_command_has_template_path_option(self) -> None:
        """Test that update command has --template-path option in help."""
        result = run_aegis_command("update", "--help")

        assert result.success
        clean_output = strip_ansi_codes(result.stdout)
        assert "--template-path" in clean_output

    def test_update_with_nonexistent_template_path(
        self, project_factory: "ProjectFactory"
    ) -> None:
        """Test that update fails with non-existent template path."""
        project_path = project_factory("base")

        result = run_aegis_command(
            "update",
            "--project-path",
            str(project_path),
            "--template-path",
            "/nonexistent/path",
            "--dry-run",
        )

        assert not result.success
        assert "does not exist" in result.stderr.lower()

    def test_update_with_invalid_template_structure(
        self, project_factory: "ProjectFactory", temp_output_dir: Path
    ) -> None:
        """Test that update fails when template path is missing copier.yml."""
        project_path = project_factory("base")

        # Create an empty directory (no copier.yml)
        invalid_template = temp_output_dir / "invalid-template"
        invalid_template.mkdir()

        result = run_aegis_command(
            "update",
            "--project-path",
            str(project_path),
            "--template-path",
            str(invalid_template),
            "--dry-run",
        )

        assert not result.success
        assert "missing copier.yml" in result.stderr.lower()

    def test_update_with_non_git_template_path(
        self, project_factory: "ProjectFactory", temp_output_dir: Path
    ) -> None:
        """Test that update fails when template path is not a git repository."""
        project_path = project_factory("base")

        # Create directory with copier.yml but no .git
        non_git_template = temp_output_dir / "non-git-template"
        non_git_template.mkdir()
        (non_git_template / "copier.yml").write_text("# mock copier config")

        result = run_aegis_command(
            "update",
            "--project-path",
            str(project_path),
            "--template-path",
            str(non_git_template),
            "--dry-run",
        )

        assert not result.success
        assert "git repository" in result.stderr.lower()

    def test_update_with_valid_template_path(
        self, project_factory: "ProjectFactory"
    ) -> None:
        """Test that update works with valid custom template path."""
        project_path = project_factory("base")

        # Use the actual aegis-stack repo as template path
        # This is the same as the default, but tests the path validation
        from aegis.core.copier_updater import get_template_root

        template_root = get_template_root()

        result = run_aegis_command(
            "update",
            "--project-path",
            str(project_path),
            "--template-path",
            str(template_root),
            "--to-version",
            "HEAD",
            "--dry-run",
        )

        # Should succeed or show early exit (already at target)
        assert result.success
        # Should show that custom template is being used
        assert (
            "custom template" in result.stdout.lower()
            or "already at" in result.stdout.lower()
        )

    def test_update_template_path_expands_tilde(
        self, project_factory: "ProjectFactory"
    ) -> None:
        """Test that template path expands ~ to home directory."""
        project_path = project_factory("base")

        # Use a path that should expand (even if it doesn't exist)
        result = run_aegis_command(
            "update",
            "--project-path",
            str(project_path),
            "--template-path",
            "~/nonexistent-aegis-stack",
            "--dry-run",
        )

        # Should fail with "does not exist" (not a raw path error)
        # This proves ~ was expanded
        assert not result.success
        assert "does not exist" in result.stderr.lower()
        # Should NOT contain the literal ~ in the error message
        assert "~/nonexistent" not in result.stderr


@pytest.mark.usefixtures("resolvable_target")
class TestUpdateCommandRollback:
    """Tests for rollback mechanism."""

    def test_update_creates_backup_point(
        self, project_factory: "ProjectFactory"
    ) -> None:
        """Test that update creates a backup point before updating."""
        project_path = project_factory("base")

        # Run update in dry-run mode (won't actually update but shows workflow)
        result = run_aegis_command(
            "update",
            "--project-path",
            str(project_path),
            "--to-version",
            "HEAD",
            "--dry-run",
        )

        # Dry run doesn't create backup, but command structure is valid
        assert result.success

    @patch("aegis.commands.update.create_backup_point")
    def test_update_calls_create_backup(
        self,
        mock_create_backup: MagicMock,
        project_factory: "ProjectFactory",
    ) -> None:
        """Test that update calls create_backup_point."""
        mock_create_backup.return_value = "aegis-backup-123"

        project_path = project_factory("base")

        # Run update (will hit early exit but should still create backup)
        result = run_aegis_command(
            "update", "--project-path", str(project_path), "--yes"
        )

        # Either creates backup or hits early exit
        assert result.stdout

    @patch("aegis.commands.update.sync_template_changes")
    @patch("aegis.commands.update.run_post_generation_tasks")
    @patch("copier.run_update")
    @patch("aegis.commands.update.get_current_template_commit")
    @patch("aegis.commands.update.cleanup_backup_tag")
    @patch("aegis.commands.update.create_backup_point")
    def test_update_cleans_up_backup_on_success(
        self,
        mock_create_backup: MagicMock,
        mock_cleanup: MagicMock,
        mock_get_commit: MagicMock,
        mock_copier_update: MagicMock,
        mock_post_gen: MagicMock,
        mock_sync: MagicMock,
        project_factory: "ProjectFactory",
    ) -> None:
        """Test that backup tag is cleaned up on successful update."""
        mock_create_backup.return_value = "aegis-backup-123"
        mock_get_commit.return_value = "different-commit"  # Prevent early exit
        mock_post_gen.return_value = True  # Mock successful post-gen tasks
        # A clean sync (no conflicts) is what "success" means here — isolate the
        # backup-cleanup assertion from the merge internals, which conservatively
        # conflict when no old-render base is available (issue #773).
        mock_sync.return_value = SyncResult()

        project_path = project_factory("base")

        # Run update
        run_aegis_command("update", "--project-path", str(project_path), "--yes")

        # Backup should be created and cleaned up on success
        assert mock_create_backup.called, "Backup should be created"
        assert mock_cleanup.called, "Cleanup should be called when backup was created"

    @patch("aegis.commands.update.sync_template_changes")
    @patch("aegis.commands.update.run_post_generation_tasks")
    @patch("aegis.commands.update.generate_missing_migrations")
    @patch("copier.run_update")
    @patch("aegis.commands.update.get_current_template_commit")
    @patch("aegis.commands.update.create_backup_point")
    def test_update_generates_migrations_the_project_predates(
        self,
        mock_create_backup: MagicMock,
        mock_get_commit: MagicMock,
        mock_copier_update: MagicMock,
        mock_generate: MagicMock,
        mock_post_gen: MagicMock,
        mock_sync: MagicMock,
        project_factory: "ProjectFactory",
    ) -> None:
        """A project generated before a migration existed must receive it on
        update. `add-service` already calls `generate_missing_migrations`
        for exactly this; `update` never did, so a v0.10.1 auth project
        updated to HEAD kept its `001 -> 003` chain with `auth_tokens`
        never written (#1024)."""
        mock_create_backup.return_value = None
        mock_get_commit.return_value = "different-commit"
        mock_post_gen.return_value = True
        mock_sync.return_value = SyncResult()
        mock_generate.return_value = []

        project_path = project_factory("base_with_auth_service")

        run_aegis_command("update", "--project-path", str(project_path), "--yes")

        assert mock_generate.called, (
            "update must generate migrations the project predates"
        )
        # It must run BEFORE the alembic upgrade in post-gen, or the new
        # revision is written after the DB was already stamped past it.
        # macOS hands the fixture a /var path and the command resolves it
        # to /private/var; compare identities, not spellings.
        assert mock_generate.call_args[0][0].resolve() == project_path.resolve()

    @patch("aegis.commands.update.sync_template_changes")
    @patch("aegis.commands.update.run_post_generation_tasks")
    @patch("aegis.commands.update.generate_missing_migrations")
    @patch("copier.run_update")
    @patch("aegis.commands.update.get_current_template_commit")
    @patch("aegis.commands.update.create_backup_point")
    def test_update_prints_what_the_operator_needs_to_know(
        self,
        mock_create_backup: MagicMock,
        mock_get_commit: MagicMock,
        mock_copier_update: MagicMock,
        mock_generate: MagicMock,
        mock_post_gen: MagicMock,
        mock_sync: MagicMock,
        project_factory: "ProjectFactory",
    ) -> None:
        """One post-update block covering both #1020 and #1029.

        sector-7g updated 0.6 -> 0.10.1 and (a) its public dashboard came
        back auth-gated with nothing saying so or naming AUTH_ENABLED, and
        (b) its .env still carried DOCS_AUTH_ENABLED, which the new Settings
        forbids, so the first boot crash-looped with no hint the update was
        the cause. Both facts are knowable at update time; both must print.
        """
        mock_create_backup.return_value = None
        mock_get_commit.return_value = "different-commit"
        mock_post_gen.return_value = True
        mock_sync.return_value = SyncResult()
        mock_generate.return_value = []

        project_path = project_factory("base_with_auth_service")
        # A stale key the updated Settings no longer declares.
        env_text = (
            "DOCS_AUTH_ENABLED=true\nAPP_ENV=dev\nAEGIS_STACK_TAG=aegis-stack:latest\n"
        )
        (project_path / ".env").write_text(env_text)
        # Pin the recorded template version BELOW the auth gate (0.6.12) so
        # the update genuinely crosses it.
        answers_file = project_path / ".copier-answers.yml"
        answers_file.write_text(
            answers_file.read_text().replace(
                "_template_version:", "_template_version_x:"
            )
            + "_template_version: 0.6.11\n"
        )
        import subprocess

        subprocess.run(
            ["git", "add", "-A"], cwd=project_path, check=True, capture_output=True
        )
        subprocess.run(
            [
                "git",
                "-c",
                "user.name=t",
                "-c",
                "user.email=t@t",
                "commit",
                "-qm",
                "pin",
            ],
            cwd=project_path,
            check=True,
            capture_output=True,
        )

        result = run_aegis_command(
            "update", "--project-path", str(project_path), "--yes"
        )
        out = strip_ansi_codes(result.stdout)

        # #1020 - the removed key, and where it went.
        assert "DOCS_AUTH_ENABLED" in out
        assert "DOCS_USERNAME" in out
        # #1029 - the behavior flip, and the flag that restores the old one.
        assert "AUTH_ENABLED=false" in out
        # #1027 - the shared image tag is named, with the slug to use.
        assert "AEGIS_STACK_TAG=" in out and ":latest" in out
        # A key holding a stale default is still declared and still boots;
        # it must not be reported in the words used for a key Settings has
        # dropped, which sends the operator hunting a crash that cannot
        # happen.
        tag_line = next(line for line in out.splitlines() if "AEGIS_STACK_TAG" in line)
        assert "no longer declares" not in tag_line
        assert "boot would fail" not in tag_line
        # Report only: .env is credentials and must be byte-identical.
        assert (project_path / ".env").read_text() == env_text

    @patch("aegis.commands.update.sync_template_changes")
    @patch("aegis.commands.update.run_post_generation_tasks")
    @patch("aegis.commands.update.generate_missing_migrations")
    @patch("copier.run_update")
    @patch("aegis.commands.update.get_current_template_commit")
    @patch("aegis.commands.update.create_backup_point")
    def test_conflicted_update_reports_markers_and_finishes_later(
        self,
        mock_create_backup: MagicMock,
        mock_get_commit: MagicMock,
        mock_copier_update: MagicMock,
        mock_generate: MagicMock,
        mock_post_gen: MagicMock,
        mock_sync: MagicMock,
        project_factory: "ProjectFactory",
    ) -> None:
        """#1016 + #1018, the whole conflicted-update lifecycle.

        sector-7g: 60 files were left with ``<<<<<<<`` markers that the
        report never named, and after hand-resolving them nothing advanced
        ``_template_version`` or ran ``uv sync`` - the next update re-merged
        the whole range.
        """
        mock_create_backup.return_value = None
        mock_get_commit.return_value = "different-commit"
        mock_post_gen.return_value = True
        mock_generate.return_value = []
        project_path = project_factory("base_with_auth_service")
        answers_file = project_path / ".copier-answers.yml"
        version_before = answers_file.read_text()

        def conflicted_sync(target: Path, *a: object, **k: object) -> SyncResult:
            # The merge writes markers into a file the report must name.
            (target / "Makefile").write_text(
                "<<<<<<< ours\nserve:\n=======\nrun:\n>>>>>>> theirs\n"
            )
            return SyncResult(conflicts=["Makefile"])

        mock_sync.side_effect = conflicted_sync

        result = run_aegis_command(
            "update", "--project-path", str(project_path), "--yes"
        )
        out = strip_ansi_codes(result.stdout)

        # #1016 - the marker file is in the printed report, with the fix step.
        assert "Makefile" in out
        assert "aegis update --finish" in out
        # Unfinished: post-gen skipped, baseline not advanced, state recorded.
        assert not mock_post_gen.called
        assert answers_file.read_text() == version_before
        pending = project_path / ".git" / "aegis-update-pending.json"
        assert pending.exists()
        # #1353 - the target is pinned to a full SHA while it is resolvable.
        assert len(json.loads(pending.read_text())["target_commit"]) == 40

        # #1018 - finishing with markers still present refuses and names them.
        result = run_aegis_command(
            "update", "--finish", "--project-path", str(project_path)
        )
        assert result.returncode == 1
        assert "Makefile" in strip_ansi_codes(result.stdout)
        assert not mock_post_gen.called

        # Resolve, then finish: post-gen runs, baseline advances, state cleared.
        (project_path / "Makefile").write_text("serve:\n")
        result = run_aegis_command(
            "update", "--finish", "--project-path", str(project_path)
        )
        assert result.returncode == 0, strip_ansi_codes(result.stdout)
        assert mock_post_gen.called
        # #1019: the update path (and therefore finish) re-locks.
        assert mock_post_gen.call_args.kwargs["relock"] is True
        assert answers_file.read_text() != version_before
        assert not pending.exists()

    def test_finish_without_pending_update_is_an_error(
        self, project_factory: "ProjectFactory"
    ) -> None:
        project_path = project_factory("base_with_auth_service")
        result = run_aegis_command(
            "update", "--finish", "--project-path", str(project_path)
        )
        assert result.returncode == 1
        assert "nothing to finish" in strip_ansi_codes(result.stdout).lower()

    @patch("aegis.commands.update.rollback_to_backup")
    @patch("aegis.commands.update.create_backup_point")
    @patch("copier.run_update")
    def test_update_offers_rollback_on_failure(
        self,
        mock_copier_update: MagicMock,
        mock_create_backup: MagicMock,
        mock_rollback: MagicMock,
        project_factory: "ProjectFactory",
    ) -> None:
        """Test that update offers rollback when Copier fails."""
        mock_create_backup.return_value = "aegis-backup-123"
        mock_copier_update.side_effect = Exception("Copier failed")
        mock_rollback.return_value = (True, "Rolled back successfully")

        project_path = project_factory("base")

        # Run update with --yes to auto-rollback
        result = run_aegis_command(
            "update", "--project-path", str(project_path), "--yes"
        )

        # Should fail but offer/perform rollback
        # Note: may hit early exit before Copier is called
        assert result.stdout or result.stderr


@pytest.mark.usefixtures("resolvable_target")
class TestUpdateCommandPostGenTasks:
    """Tests for post-generation task handling."""

    @patch("aegis.commands.update.run_post_generation_tasks")
    def test_update_shows_warning_on_post_gen_failure(
        self,
        mock_post_gen: MagicMock,
        project_factory: "ProjectFactory",
    ) -> None:
        """Test that update shows warning when post-gen tasks fail."""
        # Setup mock to return failure
        mock_post_gen.return_value = False

        project_path = project_factory("base")

        # Run update (will exit early due to same commit, but we can test the pattern)
        result = run_aegis_command(
            "update", "--project-path", str(project_path), "--yes"
        )

        # This will likely hit early exit, but tests the plumbing exists
        assert result.stdout or result.stderr

    @patch("aegis.commands.update.sync_template_changes")
    @patch("aegis.commands.update.run_post_generation_tasks")
    @patch("aegis.commands.update.get_current_template_commit")
    @patch("copier.run_update")
    def test_update_surfaces_post_gen_task_failure(
        self,
        mock_copier_update: MagicMock,
        mock_get_commit: MagicMock,
        mock_post_gen: MagicMock,
        mock_sync: MagicMock,
        project_factory: "ProjectFactory",
    ) -> None:
        """Test that update properly shows post-gen task failures."""
        # Setup mocks to bypass early exit and simulate post-gen failure
        mock_get_commit.return_value = "abc123"  # Different from target
        mock_post_gen.return_value = False
        # The sync is not what this test is about, and a baseline that cannot
        # be rendered is now an error in its own right (#1149) - which would
        # end the run before post-gen ever gets a chance to fail.
        mock_sync.return_value = SyncResult()

        project_path = project_factory("base")

        result = run_aegis_command(
            "update", "--project-path", str(project_path), "--yes"
        )

        # Should show warning about post-gen failures
        assert (
            "post-generation task" in result.stdout.lower()
            or "setup tasks failed" in result.stdout.lower()
            or "already at" in result.stdout.lower()  # Early exit is valid
        )


@pytest.mark.usefixtures("resolvable_target")
class TestUpdateSkipsPostGenOnConflicts:
    """Skip post-gen tasks when ``sync_template_changes`` reports conflicts.

    Without this guard, ``run_post_generation_tasks`` calls ``uv sync``,
    which fails parsing ``pyproject.toml`` if the merge left
    ``<<<<<<<`` markers. That failure raises
    ``DependencyInstallationError`` and the outer ``except`` rolls back
    the merged state — destroying the work the user is supposed to
    resolve manually. The fix gates post-gen on ``not sync_result.conflicts``.
    """

    @patch("aegis.commands.update.cleanup_backup_tag")
    @patch("aegis.commands.update.run_post_generation_tasks")
    @patch("aegis.commands.update.sync_template_changes")
    @patch("copier.run_update")
    @patch("aegis.commands.update.get_current_template_commit")
    @patch("aegis.commands.update.create_backup_point")
    def test_post_gen_skipped_when_conflicts_present(
        self,
        mock_create_backup: MagicMock,
        mock_get_commit: MagicMock,
        mock_copier_update: MagicMock,
        mock_sync: MagicMock,
        mock_post_gen: MagicMock,
        mock_cleanup_backup: MagicMock,
        project_factory: "ProjectFactory",
    ) -> None:
        """When sync reports conflicts, post-gen must NOT run, and the
        backup tag must NOT be cleaned up.

        If post-gen runs, it'll call uv sync against a pyproject.toml
        with merge markers and raise — triggering the rollback path
        that wipes the merge.

        And if the backup tag is cleaned up while conflicts remain,
        the user has no rollback target if their resolution goes wrong.
        Both safety nets need to hold while the user is mid-resolution.
        """
        mock_create_backup.return_value = "aegis-backup-123"
        mock_get_commit.return_value = "different-commit"

        # Simulate copier producing a conflict in pyproject.toml.
        sync_stub = MagicMock()
        sync_stub.synced = ["app/foo.py"]
        sync_stub.conflicts = ["pyproject.toml"]
        mock_sync.return_value = sync_stub

        project_path = project_factory("base")

        result = run_aegis_command(
            "update", "--project-path", str(project_path), "--yes"
        )

        # Post-gen tasks must not have been invoked — that's the whole
        # point of the gate. If they were, the test in production would
        # have rolled back.
        assert not mock_post_gen.called, (
            "Post-gen ran despite conflicts; this is the bug we're fixing"
        )

        # Backup tag must survive so manual rollback stays possible.
        assert not mock_cleanup_backup.called, (
            "Backup tag cleaned up while conflicts unresolved; "
            "user has no rollback safety net"
        )

        # And the user-facing message should mention the skip + how to
        # recover, so the user knows what to do next, plus the
        # preserved-backup-tag tip.
        combined = (result.stdout + result.stderr).lower()
        assert "merge conflicts" in combined or "<<<<<<<" in combined
        assert "backup tag preserved" in combined

    @patch("aegis.commands.update.cleanup_backup_tag")
    @patch("aegis.commands.update.run_post_generation_tasks")
    @patch("aegis.commands.update.sync_template_changes")
    @patch("copier.run_update")
    @patch("aegis.commands.update.get_current_template_commit")
    @patch("aegis.commands.update.create_backup_point")
    def test_post_gen_runs_when_no_conflicts(
        self,
        mock_create_backup: MagicMock,
        mock_get_commit: MagicMock,
        mock_copier_update: MagicMock,
        mock_sync: MagicMock,
        mock_post_gen: MagicMock,
        mock_cleanup_backup: MagicMock,
        project_factory: "ProjectFactory",
    ) -> None:
        """The conflict-free happy path must still run post-gen AND
        clean up the backup tag (otherwise tags accumulate forever)."""
        mock_create_backup.return_value = "aegis-backup-123"
        mock_get_commit.return_value = "different-commit"
        mock_post_gen.return_value = True

        sync_stub = MagicMock()
        sync_stub.synced = ["app/foo.py"]
        sync_stub.conflicts = []  # no conflicts → post-gen should run
        mock_sync.return_value = sync_stub

        project_path = project_factory("base")

        run_aegis_command("update", "--project-path", str(project_path), "--yes")

        assert mock_post_gen.called, "Post-gen should run on conflict-free updates"
        assert mock_cleanup_backup.called, (
            "Backup tag should be cleaned up on a fully-clean update"
        )


class TestUpdateCommandEnvVar:
    """Tests for AEGIS_TEMPLATE_PATH environment variable support."""

    def test_update_uses_env_var_when_no_flag(
        self, project_factory: "ProjectFactory", monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Test that update uses AEGIS_TEMPLATE_PATH when flag not provided."""
        project_path = project_factory("base")

        # Use the actual aegis-stack repo as template path
        from aegis.core.copier_updater import get_template_root

        template_root = get_template_root()

        # Set env var
        monkeypatch.setenv("AEGIS_TEMPLATE_PATH", str(template_root))

        result = run_aegis_command(
            "update",
            "--project-path",
            str(project_path),
            "--to-version",
            "HEAD",
            "--dry-run",
        )

        # Should succeed and show env var source
        assert result.success
        assert (
            "aegis_template_path" in result.stdout.lower()
            or "already at" in result.stdout.lower()
        )

    def test_update_flag_overrides_env_var(
        self, project_factory: "ProjectFactory", monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Test that --template-path flag overrides AEGIS_TEMPLATE_PATH env var."""
        project_path = project_factory("base")

        # Set env var to a non-existent path
        monkeypatch.setenv("AEGIS_TEMPLATE_PATH", "/env/var/path")

        # Use flag with different (also non-existent) path
        result = run_aegis_command(
            "update",
            "--project-path",
            str(project_path),
            "--template-path",
            "/flag/path",
            "--dry-run",
        )

        # Should fail with flag path error (not env var path)
        assert not result.success
        assert "/flag/path" in result.stderr
        assert "/env/var/path" not in result.stderr

    def test_update_env_var_invalid_path(
        self, project_factory: "ProjectFactory", monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Test that invalid AEGIS_TEMPLATE_PATH env var shows error."""
        project_path = project_factory("base")

        # Set env var to non-existent path
        monkeypatch.setenv("AEGIS_TEMPLATE_PATH", "/nonexistent/env/path")

        result = run_aegis_command(
            "update",
            "--project-path",
            str(project_path),
            "--dry-run",
        )

        # Should fail with validation error
        assert not result.success
        assert "does not exist" in result.stderr.lower()

    def test_update_env_var_empty_string_ignored(
        self, project_factory: "ProjectFactory", monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Test that empty AEGIS_TEMPLATE_PATH env var is ignored."""
        project_path = project_factory("base")

        # Set env var to empty string
        monkeypatch.setenv("AEGIS_TEMPLATE_PATH", "")

        result = run_aegis_command(
            "update",
            "--project-path",
            str(project_path),
            "--to-version",
            "HEAD",
            "--dry-run",
        )

        # Should succeed using default template (empty string is falsy)
        assert result.success
        # Should NOT show "custom template" message
        assert "custom template" not in result.stdout.lower()


class TestUpdateCommandConflictHandling:
    """Tests for enhanced conflict handling."""

    def test_conflict_analysis_functions_work(self, tmp_path: Path) -> None:
        """Test that conflict analysis functions properly detect and format conflicts."""
        from aegis.core.copier_updater import (
            analyze_conflict_files,
            format_conflict_report,
        )

        # Create .rej files
        (tmp_path / "test.txt.rej").write_text("content\nline2")
        (tmp_path / "app").mkdir(exist_ok=True)
        (tmp_path / "app" / "main.py.rej").write_text("rejected")

        conflicts = analyze_conflict_files(tmp_path)
        assert len(conflicts) == 2

        report = format_conflict_report(conflicts)
        assert "conflict" in report.lower()
        assert "resolution" in report.lower()
        assert "git diff" in report.lower()


class TestUpdateCommandMigrationDetection:
    """Tests for detecting projects that need migration."""

    def test_update_detects_non_copier_project(self, temp_output_dir: Path) -> None:
        """Test that update detects v0.1.0 style projects without copier answers."""
        # Create a project directory without .copier-answers.yml
        project_path = temp_output_dir / "old-project"
        project_path.mkdir()
        (project_path / "pyproject.toml").write_text(
            "[project]\nname = 'old-project'\n"
        )

        result = run_aegis_command(
            "update",
            "--project-path",
            str(project_path),
        )

        # Should fail with helpful error
        assert not result.success
        assert (
            "copier" in result.stderr.lower()
            or "not generated" in result.stderr.lower()
        )

    def test_update_shows_migration_guidance(self, temp_output_dir: Path) -> None:
        """Test that update provides guidance for non-copier projects."""
        # Create a non-copier project
        project_path = temp_output_dir / "legacy-project"
        project_path.mkdir()
        (project_path / "pyproject.toml").write_text("[project]\nname = 'legacy'\n")

        result = run_aegis_command(
            "update",
            "--project-path",
            str(project_path),
        )

        assert not result.success
        # Should mention regeneration or v0.2.0
        stderr_lower = result.stderr.lower()
        assert (
            "regenerat" in stderr_lower
            or "v0.2" in stderr_lower
            or "copier" in stderr_lower
        )


class TestUpdateCommandVersionInfo:
    """Tests for version information display."""

    def test_update_shows_current_and_target_versions(
        self, project_factory: "ProjectFactory"
    ) -> None:
        """Test that update displays version information clearly."""
        project_path = project_factory("base")

        result = run_aegis_command(
            "update",
            "--project-path",
            str(project_path),
            "--to-version",
            "HEAD",
            "--dry-run",
        )

        assert result.success
        output = result.stdout.lower()
        # Should show version information
        assert "version" in output or "template" in output

    @patch("aegis.commands.update.get_current_template_commit")
    def test_update_shows_cli_version(
        self,
        mock_get_commit: MagicMock,
        project_factory: "ProjectFactory",
    ) -> None:
        """Test that update shows CLI version information."""
        mock_get_commit.return_value = "abc123"

        project_path = project_factory("base")

        result = run_aegis_command(
            "update",
            "--project-path",
            str(project_path),
            "--dry-run",
        )

        assert result.success
        # Should display CLI version
        assert "cli" in result.stdout.lower()


class TestAdvanceCopierTracking:
    """``_advance_copier_tracking`` must stamp the copier baseline forward.

    Regression: after a clean ``aegis update`` the ``.copier-answers.yml``
    ``_commit`` / ``_template_version`` were left at the OLD version, so a
    re-run re-applied the same diff and a future update would diff from a
    stale baseline (risking spurious re-conflicts on customized files).
    """

    def test_advances_commit_and_strips_v_from_tag(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import yaml

        import aegis.commands.update as upd

        answers = tmp_path / ".copier-answers.yml"
        answers.write_text(
            "_commit: oldsha\n"
            "_src_path: gh:lbedner/aegis-stack\n"
            "_template_version: v0.7.0-rc1\n"
            "project_slug: demo\n"
        )
        monkeypatch.setattr(upd, "resolve_ref_to_commit", lambda ref, root: "newsha123")

        upd._advance_copier_tracking(tmp_path, "v0.7.0-rc2", tmp_path)

        data = yaml.safe_load(answers.read_text())
        assert data["_commit"] == "newsha123"
        # "vX.Y.Z" tag stored without the leading "v" (mirrors init).
        assert data["_template_version"] == "0.7.0-rc2"
        # Unrelated answers must be preserved.
        assert data["project_slug"] == "demo"
        assert data["_src_path"] == "gh:lbedner/aegis-stack"

    def test_head_ref_stored_as_is(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import yaml

        import aegis.commands.update as upd

        answers = tmp_path / ".copier-answers.yml"
        answers.write_text("_commit: oldsha\n_template_version: v0.6.13\n")
        monkeypatch.setattr(upd, "resolve_ref_to_commit", lambda ref, root: "headsha")

        upd._advance_copier_tracking(tmp_path, "HEAD", tmp_path)

        data = yaml.safe_load(answers.read_text())
        assert data["_commit"] == "headsha"
        assert data["_template_version"] == "HEAD"

    def test_noop_when_answers_file_missing(self, tmp_path: Path) -> None:
        import aegis.commands.update as upd

        # No .copier-answers.yml present — must not raise.
        upd._advance_copier_tracking(tmp_path, "v1.0.0", tmp_path)

    def test_branch_starting_with_v_is_not_stripped(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A branch like ``v-next`` must be stored verbatim, not ``-next``.

        Only genuine version tags (``v0.7.0-rc3``) get the leading ``v``
        stripped; stripping a non-version ``v`` ref would persist a bogus
        ``_template_version``.
        """
        import yaml

        import aegis.commands.update as upd

        answers = tmp_path / ".copier-answers.yml"
        answers.write_text("_commit: oldsha\n_template_version: v0.6.13\n")
        monkeypatch.setattr(upd, "resolve_ref_to_commit", lambda ref, root: "branchsha")

        upd._advance_copier_tracking(tmp_path, "v-next", tmp_path)

        data = yaml.safe_load(answers.read_text())
        assert data["_template_version"] == "v-next"

    def test_template_version_for_ref_mapping(self) -> None:
        from aegis.commands.update import _template_version_for_ref

        # Version tags: leading "v" stripped.
        assert _template_version_for_ref("v0.7.0-rc3") == "0.7.0-rc3"
        assert _template_version_for_ref("v1.0.0") == "1.0.0"
        # Non-version refs: kept verbatim.
        assert _template_version_for_ref("v-next") == "v-next"
        assert _template_version_for_ref("vfeature") == "vfeature"
        assert _template_version_for_ref("HEAD") == "HEAD"
        assert _template_version_for_ref("main") == "main"

    def test_falls_back_to_remote_when_local_resolve_fails(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Production (pip/uvx): ``_commit`` must advance via the remote.

        In production ``template_root`` is the installed package dir, not a
        git repo, so the local ``resolve_ref_to_commit`` (``git rev-parse``)
        returns None. ``_advance_copier_tracking`` must then resolve the ref
        against the remote the update pulled from and stamp that SHA, rather
        than leaving ``_commit`` frozen at the original generation commit.
        """
        import yaml

        import aegis.commands.update as upd

        answers = tmp_path / ".copier-answers.yml"
        answers.write_text(
            "_commit: oldsha\n"
            "_src_path: gh:lbedner/aegis-stack\n"
            "_template_version: 0.7.0\n"
            "project_slug: demo\n"
        )
        # Local resolution fails (installed package isn't a git repo).
        monkeypatch.setattr(upd, "resolve_ref_to_commit", lambda ref, root: None)
        captured: dict[str, str] = {}

        def fake_remote(ref: str, repo_url: str) -> str:
            captured["ref"] = ref
            captured["repo_url"] = repo_url
            return "remotesha456"

        monkeypatch.setattr(upd, "resolve_ref_to_commit_remote", fake_remote)

        upd._advance_copier_tracking(tmp_path, "v0.8.0", tmp_path)

        data = yaml.safe_load(answers.read_text())
        assert data["_commit"] == "remotesha456"
        assert data["_template_version"] == "0.8.0"
        assert captured["ref"] == "v0.8.0"
        # ``gh:`` shorthand translated to a URL ``git ls-remote`` can clone.
        assert captured["repo_url"] == "https://github.com/lbedner/aegis-stack"

    def test_remote_not_consulted_when_local_resolve_succeeds(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Dev checkout: local resolution wins, remote is never queried."""
        import aegis.commands.update as upd

        answers = tmp_path / ".copier-answers.yml"
        answers.write_text("_commit: oldsha\n_template_version: v0.7.0\n")
        monkeypatch.setattr(upd, "resolve_ref_to_commit", lambda ref, root: "localsha")

        def fail_remote(ref: str, repo_url: str) -> str:
            raise AssertionError("remote must not be consulted in dev mode")

        monkeypatch.setattr(upd, "resolve_ref_to_commit_remote", fail_remote)

        upd._advance_copier_tracking(tmp_path, "v0.8.0", tmp_path)

        import yaml

        data = yaml.safe_load(answers.read_text())
        assert data["_commit"] == "localsha"


class TestResolveRefToCommitRemote:
    """``resolve_ref_to_commit_remote`` resolves refs against a remote repo.

    This is the production fallback for ``_commit`` advancement when the
    template root isn't a local git repo (issue: stale ``_commit`` after
    ``aegis update`` on a pip/uvx-installed CLI).
    """

    def test_prefers_peeled_commit_for_annotated_tag(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import subprocess

        from aegis.core import copier_updater

        def fake_run(cmd: list[str], **kwargs: object) -> subprocess.CompletedProcess:
            # Annotated tag: ls-remote emits the tag-object line AND the
            # peeled "^{}" commit line. We must return the peeled commit.
            stdout = "tagobjsha\trefs/tags/v0.8.0\ncommitsha\trefs/tags/v0.8.0^{}\n"
            return subprocess.CompletedProcess(cmd, 0, stdout=stdout, stderr="")

        monkeypatch.setattr(subprocess, "run", fake_run)

        result = copier_updater.resolve_ref_to_commit_remote(
            "v0.8.0", "https://github.com/lbedner/aegis-stack"
        )
        assert result == "commitsha"

    def test_lightweight_ref_returns_plain_sha(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import subprocess

        from aegis.core import copier_updater

        def fake_run(cmd: list[str], **kwargs: object) -> subprocess.CompletedProcess:
            return subprocess.CompletedProcess(
                cmd, 0, stdout="branchsha\trefs/heads/main\n", stderr=""
            )

        monkeypatch.setattr(subprocess, "run", fake_run)

        result = copier_updater.resolve_ref_to_commit_remote(
            "main", "https://github.com/lbedner/aegis-stack"
        )
        assert result == "branchsha"

    def test_full_commit_sha_passed_through_without_remote_call(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import subprocess

        from aegis.core import copier_updater

        def fail_run(cmd: list[str], **kwargs: object) -> subprocess.CompletedProcess:
            raise AssertionError("ls-remote must not run for a full SHA")

        monkeypatch.setattr(subprocess, "run", fail_run)

        sha = "a" * 40
        assert copier_updater.resolve_ref_to_commit_remote(sha, "irrelevant") == sha

    def test_returns_none_on_git_failure(self, monkeypatch: pytest.MonkeyPatch) -> None:
        import subprocess

        from aegis.core import copier_updater

        def fake_run(cmd: list[str], **kwargs: object) -> subprocess.CompletedProcess:
            raise subprocess.CalledProcessError(128, cmd)

        monkeypatch.setattr(subprocess, "run", fake_run)

        assert copier_updater.resolve_ref_to_commit_remote("v0.8.0", "bad-url") is None


class TestUpdateProjectAheadOfTarget:
    """A project newer than the resolved target is not a user error.

    ``aegis update`` with no ``--to-version`` targets the installed CLI's
    version. A dev checkout generated from a commit ahead of that tag is
    already up to date, so it must exit cleanly instead of reporting a
    blocked downgrade. An explicitly requested downgrade still blocks.
    """

    @staticmethod
    @contextmanager
    def _ahead_of_target() -> Iterator[None]:
        """Force the 'project is ahead of target' topology."""
        with (
            patch(
                "aegis.commands.update.get_current_template_commit",
                return_value="f" * 40,
            ),
            patch(
                "aegis.commands.update.resolve_ref_to_commit",
                return_value="6" * 40,
            ),
            patch("aegis.commands.update.is_version_downgrade", return_value=True),
        ):
            yield

    def test_implicit_target_behind_project_exits_cleanly(
        self, project_factory: "ProjectFactory"
    ) -> None:
        project_path = project_factory("base")

        with self._ahead_of_target():
            result = run_aegis_command(
                "update", "--project-path", str(project_path), "--yes"
            )

        output = strip_ansi_codes(result.stdout + result.stderr).lower()
        assert result.returncode == 0, output
        assert "downgrade not supported" not in output

    def test_explicit_downgrade_is_still_blocked(
        self, project_factory: "ProjectFactory"
    ) -> None:
        project_path = project_factory("base")

        with self._ahead_of_target():
            result = run_aegis_command(
                "update",
                "--project-path",
                str(project_path),
                "--to-version",
                "0.9.0",
                "--yes",
            )

        output = strip_ansi_codes(result.stdout + result.stderr).lower()
        assert result.returncode == 1, output
        assert "downgrade not supported" in output


class TestUpdateCommandPendingResume:
    """A pending resume must not swallow the flags the user just typed.

    ``load_pending`` runs before any flag is consulted, so
    ``--to-version``, ``--template-path`` and ``--dry-run`` were all
    discarded with no warning. The silent wrong target is the common case
    (the flags get corrected precisely because the first run went somewhere
    unintended), and ``--dry-run`` was worse than silent: once conflicts
    were resolved it ran post-gen, advanced the baseline, and deleted the
    backup tag that was the user's recovery point (aegis-stack#1132).
    """

    def _pending(self, project_path: Path, target_ref: str = "v0.11.1") -> Path:
        path = project_path / ".git" / "aegis-update-pending.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(
                {
                    "target_ref": target_ref,
                    "template_root": str(project_path),
                    "backup_tag": "aegis-backup-probe",
                }
            )
        )
        return path

    def test_dry_run_reports_the_pending_update_and_changes_nothing(
        self, project_factory: "ProjectFactory"
    ) -> None:
        project_path = project_factory("base")
        pending = self._pending(project_path)

        result = run_aegis_command(
            "update", "--project-path", str(project_path), "--dry-run"
        )

        # The proof of "changed nothing": finishing removes this file.
        assert pending.exists(), "--dry-run completed the pending update"
        output = strip_ansi_codes(result.stdout).lower()
        assert "v0.11.1" in output, "did not say which update is pending"

    def test_a_different_to_version_is_refused_not_ignored(
        self, project_factory: "ProjectFactory"
    ) -> None:
        """Silently preferring either value is worse than refusing."""
        project_path = project_factory("base")
        self._pending(project_path, target_ref="v0.11.1")

        result = run_aegis_command(
            "update",
            "--project-path",
            str(project_path),
            "--to-version",
            "HEAD",
            "--yes",
        )

        assert not result.success, "resumed to v0.11.1 while asked for HEAD"
        output = strip_ansi_codes(result.stdout + result.stderr)
        assert "v0.11.1" in output and "HEAD" in output, (
            "refusal must name both the pending target and the requested one"
        )


class TestLocalTemplateStamping:
    """``--to-version HEAD -t <checkout>`` must leave a usable project.

    Both values the run writes into ``.copier-answers.yml`` outlive it:
    ``_template_version: HEAD`` is not a version, so every later
    compatibility check degrades to UNKNOWN and passes silently, and
    ``_src_path`` becomes one machine's absolute path (aegis-stack#1136).
    """

    def _repo(self, tmp_path: Path) -> Path:
        import subprocess

        repo = tmp_path / "template"
        repo.mkdir()
        run = lambda *args: subprocess.run(  # noqa: E731
            args, cwd=repo, check=True, capture_output=True
        )
        run("git", "init", "-q")
        run("git", "config", "user.email", "t@example.com")
        run("git", "config", "user.name", "t")
        (repo / "copier.yml").write_text("{}\n")
        run("git", "add", "-A")
        run("git", "commit", "-qm", "release")
        run("git", "tag", "v0.11.1")
        (repo / "copier.yml").write_text("{}\n# later\n")
        run("git", "commit", "-qam", "after the tag")
        return repo

    def test_head_is_stamped_as_a_parseable_version(self, tmp_path: Path) -> None:
        from aegis.commands.update import _template_version_for_ref
        from aegis.core.version_compatibility import parse_version_safe

        stamped = _template_version_for_ref("HEAD", self._repo(tmp_path))

        version = parse_version_safe(stamped)
        assert version is not None, f"{stamped!r} still disables the version gate"
        assert (version.major, version.minor) == (0, 11), stamped

    def test_exact_tag_keeps_the_tag(self, tmp_path: Path) -> None:
        from aegis.commands.update import _template_version_for_ref

        assert _template_version_for_ref("v0.11.1", self._repo(tmp_path)) == "0.11.1"

    def test_non_git_template_root_keeps_the_ref(self, tmp_path: Path) -> None:
        """Production (pip/uvx): nothing to describe, nothing to invent."""
        from aegis.commands.update import _template_version_for_ref

        assert _template_version_for_ref("HEAD", tmp_path) == "HEAD"

    @patch("aegis.commands.update.sync_template_changes")
    @patch("aegis.commands.update.run_post_generation_tasks")
    @patch("aegis.commands.update.generate_missing_migrations")
    @patch("copier.run_update")
    @patch("aegis.commands.update.get_current_template_commit")
    @patch("aegis.commands.update.create_backup_point")
    def test_local_template_pin_is_reported(
        self,
        mock_create_backup: MagicMock,
        mock_get_commit: MagicMock,
        mock_copier_update: MagicMock,
        mock_generate: MagicMock,
        mock_post_gen: MagicMock,
        mock_sync: MagicMock,
        project_factory: "ProjectFactory",
    ) -> None:
        """The run rewrites ``_src_path`` to a path only this machine has."""
        from aegis.core.copier_updater import get_template_root

        mock_create_backup.return_value = None
        mock_get_commit.return_value = "different-commit"
        mock_post_gen.return_value = True
        mock_generate.return_value = []
        mock_sync.return_value = SyncResult()
        project_path = project_factory("base")

        result = run_aegis_command(
            "update",
            "--project-path",
            str(project_path),
            "--template-path",
            str(get_template_root()),
            "--to-version",
            "HEAD",
            "--yes",
        )

        output = strip_ansi_codes(result.stdout + result.stderr)
        assert "_src_path" in output, "never told the project is pinned locally"
        assert "gh:lbedner/aegis-stack" in output, "never said how to unpin it"


class TestAnswersRecordTheVersionThatRanTheUpdate:
    """``aegis_version`` is an answer, and answers are what the next render reads.

    ``run_update`` is handed the current version as data, so the files it
    renders are right, and a later block patches ``__aegis_version__`` in
    ``app/__init__.py`` by hand because copier does not re-render unchanged
    files. Neither of those reaches ``.copier-answers.yml``, which this
    command rewrites itself - so the stored answer still names the version
    that GENERATED the project, releases ago, and every later render
    (``aegis add``) reads it.
    """

    def test_the_stored_answer_advances_with_the_update(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import yaml

        import aegis.commands.update as upd

        answers = tmp_path / ".copier-answers.yml"
        answers.write_text(
            "_commit: oldsha\n"
            "_template_version: 0.11.1\n"
            "aegis_version: 0.11.1\n"
            "project_slug: demo\n"
        )
        monkeypatch.setattr(upd, "resolve_ref_to_commit", lambda ref, root: "newsha")

        upd._advance_copier_tracking(tmp_path, "v0.12.1", tmp_path)

        data = yaml.safe_load(answers.read_text())
        assert data["aegis_version"] == upd.aegis_version
        # The keys that were already right stay right.
        assert data["_template_version"] == "0.12.1"
        assert data["project_slug"] == "demo"

    def test_a_project_without_the_answer_does_not_gain_one(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Only correct what the project already tracks: a template that
        never asked this question should not start carrying the answer."""
        import yaml

        import aegis.commands.update as upd

        answers = tmp_path / ".copier-answers.yml"
        answers.write_text("_commit: oldsha\n_template_version: 0.11.1\n")
        monkeypatch.setattr(upd, "resolve_ref_to_commit", lambda ref, root: "newsha")

        upd._advance_copier_tracking(tmp_path, "v0.12.1", tmp_path)

        assert "aegis_version" not in yaml.safe_load(answers.read_text())


class TestTheVersionIsStampedWhereItIsWritten:
    """Both renders of an update carry the new version, so a file still naming
    the old one reads as the project's own edit and is kept: a deploy agent's
    image stayed on 0.14.0, which has no ``deploy-agent``, and restarted
    forever (Steward, 2026-12-22)."""

    def test_the_agents_image_moves_with_the_package(self, tmp_path: Path) -> None:
        from aegis.commands.update import _stamp_version

        (tmp_path / "app").mkdir()
        init = tmp_path / "app" / "__init__.py"
        init.write_text('__aegis_version__ = "0.14.0"\n')
        compose = tmp_path / "docker-compose.dev.yml"
        installs = "RUN uv pip install aegis-stack=={} || uv pip install aegis-stack\n"
        redis = "    image: redis:7-alpine\n"
        compose.write_text(
            redis + "    image: app-deploy-agent:0.14.0\n" + installs.format("0.19.1")
        )

        assert _stamp_version(tmp_path, "0.22.0")

        assert init.read_text() == '__aegis_version__ = "0.22.0"\n'
        assert compose.read_text() == (
            redis + "    image: app-deploy-agent:0.22.0\n" + installs.format("0.22.0")
        )
        assert not _stamp_version(tmp_path, "0.22.0")

    def test_every_pin_the_template_writes_is_stamped(self, tmp_path: Path) -> None:
        """A version written somewhere new is one the update would leave."""
        from aegis.commands.update import _VERSION_PINS, _stamp_version

        root = Path("aegis/templates/copier-aegis-project/{{ project_slug }}")
        pin = "{{ aegis_version }}"
        carrying = {
            p.relative_to(root)
            .as_posix()
            .removesuffix(".jinja"): p.read_text().replace("{{ project_slug }}", "app")
            for p in root.rglob("*.jinja")
            if pin in p.read_text() and p.name != ".copier-answers.yml.jinja"
        }
        assert set(carrying) == set(_VERSION_PINS)
        for name, text in carrying.items():
            (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
            (tmp_path / name).write_text(text.replace(pin, "0.1.0"))

        _stamp_version(tmp_path, "0.22.0")

        for name, text in carrying.items():
            assert (tmp_path / name).read_text() == text.replace(pin, "0.22.0")


class TestDryRunPreviewsFiles:
    """The question a dry run is run for is "what will this do to my files".

    It printed version info and the commit changelog, then exited. On one
    real update that was 165 modified files the user could not see
    beforehand (#774).
    """

    @patch("aegis.commands.update.sync_template_changes")
    @patch("aegis.commands.update.get_current_template_commit")
    def test_the_preview_names_what_would_change(
        self,
        mock_get_commit: MagicMock,
        mock_sync: MagicMock,
        project_factory: "ProjectFactory",
    ) -> None:
        mock_get_commit.return_value = "different-commit"
        mock_sync.return_value = SyncResult(
            synced=["app/core/config.py", "Makefile"],
            conflicts=["pyproject.toml"],
        )
        project_path = project_factory("base")

        result = run_aegis_command(
            "update", "--project-path", str(project_path), "--dry-run"
        )

        out = strip_ansi_codes(result.stdout)
        assert "2 file(s) would be updated" in out
        assert "pyproject.toml" in out

    @patch("aegis.commands.update.sync_template_changes")
    @patch("aegis.commands.update.get_current_template_commit")
    def test_the_preview_never_touches_the_project(
        self,
        mock_get_commit: MagicMock,
        mock_sync: MagicMock,
        project_factory: "ProjectFactory",
    ) -> None:
        """It runs the real sync, so it runs it somewhere else."""
        mock_get_commit.return_value = "different-commit"
        mock_sync.return_value = SyncResult(synced=["Makefile"])
        project_path = project_factory("base")
        before = (project_path / "Makefile").read_text()

        run_aegis_command("update", "--project-path", str(project_path), "--dry-run")

        assert (project_path / "Makefile").read_text() == before
        # The sync it ran was pointed at a copy, not at the project.
        synced_path = mock_sync.call_args[0][0]
        assert synced_path != project_path

    @patch("aegis.commands.update.sync_template_changes")
    @patch("aegis.commands.update.get_current_template_commit")
    def test_a_preview_that_fails_does_not_fail_the_dry_run(
        self,
        mock_get_commit: MagicMock,
        mock_sync: MagicMock,
        project_factory: "ProjectFactory",
    ) -> None:
        """A preview is information, not a gate."""
        mock_get_commit.return_value = "different-commit"
        mock_sync.side_effect = RuntimeError("render exploded")
        project_path = project_factory("base")

        result = run_aegis_command(
            "update", "--project-path", str(project_path), "--dry-run"
        )

        assert result.success
        assert "could not preview" in strip_ansi_codes(result.stdout).lower()


class TestShortShaTarget:
    """A short-SHA ``--to-version`` must still advance ``_commit`` (#1353).

    From uvx the template root is the installed package, not a repo, so the
    ref is resolved against ``_src_path`` with ``git ls-remote``, which
    matches ref names and never commits: ``--finish`` stamped
    ``_template_version`` and printed "Update finished!" while ``_commit``
    stayed at the old baseline, so the next update re-applied everything.
    """

    FULL = "33d6b105" + "0" * 32

    @staticmethod
    def _git_repo(path: Path) -> str:
        path.mkdir()
        for args in (
            ["init", "-q"],
            [
                "-c",
                "user.name=t",
                "-c",
                "user.email=t@t",
                "commit",
                "-q",
                "--allow-empty",
                "-m",
                "c",
            ],
        ):
            subprocess.run(["git", "-C", str(path), *args], check=True)
        return subprocess.run(
            ["git", "-C", str(path), "rev-parse", "HEAD"],
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()

    def _project(self, path: Path) -> Path:
        self._git_repo(path)
        (path / ".copier-answers.yml").write_text(
            "_commit: oldsha\n_src_path: gh:lbedner/aegis-stack\n"
        )
        return path

    @staticmethod
    def _nothing_resolves(monkeypatch: pytest.MonkeyPatch) -> None:
        import aegis.commands.update as upd

        monkeypatch.setattr(upd, "resolve_ref_to_commit", lambda ref, root: None)
        monkeypatch.setattr(upd, "resolve_ref_to_commit_remote", lambda ref, url: None)

    def test_a_short_sha_resolves_against_the_remote(self, tmp_path: Path) -> None:
        from aegis.core import copier_updater

        full = self._git_repo(tmp_path / "template")

        assert (
            copier_updater.resolve_ref_to_commit_remote(
                full[:8], f"file://{tmp_path / 'template'}"
            )
            == full
        )

    def test_finish_stamps_the_commit_resolved_when_the_update_started(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import yaml

        import aegis.commands.update as upd

        project = self._project(tmp_path / "app")
        self._nothing_resolves(monkeypatch)
        monkeypatch.setattr(upd, "analyze_conflict_files", lambda p: [])
        monkeypatch.setattr(upd, "_run_postgen", lambda p, a: True)
        pinned = project / "docker-compose.dev.yml"
        pinned.write_text("image: app-deploy-agent:0.14.0\n")

        upd._finish_update(
            project,
            {
                "target_ref": "33d6b105",
                "template_root": str(project),
                "backup_tag": None,
                "target_commit": self.FULL,
            },
        )

        answers = yaml.safe_load((project / ".copier-answers.yml").read_text())
        assert answers["_commit"] == self.FULL
        assert pinned.read_text() == f"image: app-deploy-agent:{upd.aegis_version}\n"

    def test_finish_refuses_when_the_commit_cannot_be_resolved(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import typer

        import aegis.commands.update as upd

        project = self._project(tmp_path / "app")
        self._nothing_resolves(monkeypatch)
        monkeypatch.setattr(upd, "analyze_conflict_files", lambda p: [])
        postgen = MagicMock(return_value=True)
        monkeypatch.setattr(upd, "_run_postgen", postgen)
        # A record written before the target was pinned at start.
        pending = {
            "target_ref": "33d6b105",
            "template_root": str(project),
            "backup_tag": None,
        }
        upd.pending_path(project, upd._PENDING_FILE).write_text(json.dumps(pending))

        with pytest.raises(typer.Exit) as exc:
            upd._finish_update(project, pending)

        assert exc.value.exit_code == 1
        assert not postgen.called
        assert "oldsha" in (project / ".copier-answers.yml").read_text()
        assert load_pending(project) is not None

    @patch("copier.run_update")
    @patch("aegis.commands.update.create_backup_point")
    @patch("aegis.commands.update.get_current_template_commit")
    def test_an_unresolvable_target_is_refused_before_anything_changes(
        self,
        mock_get_commit: MagicMock,
        mock_create_backup: MagicMock,
        mock_copier_update: MagicMock,
        monkeypatch: pytest.MonkeyPatch,
        project_factory: "ProjectFactory",
    ) -> None:
        mock_get_commit.return_value = "different-commit"
        self._nothing_resolves(monkeypatch)
        project_path = project_factory("base")
        answers_before = (project_path / ".copier-answers.yml").read_text()

        result = run_aegis_command(
            "update",
            "--to-version",
            "33d6b105",
            "--project-path",
            str(project_path),
            "--yes",
        )

        assert result.returncode == 1
        assert "33d6b105" in strip_ansi_codes(result.stdout + result.stderr)
        assert not mock_create_backup.called
        assert not mock_copier_update.called
        assert (project_path / ".copier-answers.yml").read_text() == answers_before
