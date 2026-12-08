"""Filesystem provisioning for Hiraku projects."""

from __future__ import annotations

import os
import shutil
from importlib.resources import as_file, files
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .errors import (
    ProjectExistsError,
    ProjectNotFoundError,
    ValidationError,
)
from .integrations import install as install_integrations
from .io import atomic_write, dump_yaml, load_yaml_mapping

if TYPE_CHECKING:
    from .storage import RecordStore


def _resolve_managed_directory(root: Path, value: str) -> Path:
    raw = Path(value).expanduser()
    if raw.is_absolute():
        return raw.resolve(strict=False)
    if ".." in raw.parts:
        raise ValueError("hiraku_dir cannot contain parent traversal")
    resolved = (root / raw).resolve(strict=False)
    if not resolved.is_relative_to(root):
        raise ValueError(f"hiraku_dir resolves outside project root: {resolved}")
    return resolved


class Project(BaseModel):
    """
    A project, its persisted settings, and its managed files.

    Attributes:
        root: Absolute project root directory.
        hiraku_dir_name: Name of the managed directory for Hiraku data.

    Args:
        root: Project directory containing the settings file and managed data.
        **data: Persisted project settings to validate and load.
    """

    model_config = ConfigDict(
        extra="forbid",
        populate_by_name=True,
        validate_assignment=True,
    )

    root: Path = Field(exclude=True, frozen=True)
    hiraku_dir_name: str = Field(
        default="hiraku",
        alias="hiraku_dir",
        min_length=1,
        exclude=True,
        frozen=True,
    )
    storage_backend: Literal["filesystem", "studio"] = Field(
        default="filesystem", alias="storage"
    )
    studio_api_url: str | None = None
    studio_project_id: str | None = None

    def __init__(self, root: Path | str, **data: Any) -> None:
        """Create a project model from its root and persisted settings.

        Args:
            root: Project directory.
            **data: Project settings validated by Pydantic.
        """
        super().__init__(root=root, **data)

    @field_validator("root", mode="before")
    @classmethod
    def resolve_root(cls, value: Path | str) -> Path:
        """Expand and resolve the project root."""
        return Path(value).expanduser().resolve()

    @model_validator(mode="after")
    def validate_hiraku_dir(self) -> Project:
        """Validate relative managed paths while allowing absolute locations."""
        _resolve_managed_directory(self.root, self.hiraku_dir_name)
        return self

    @model_validator(mode="after")
    def validate_storage_settings(self) -> Project:
        if self.storage_backend == "studio" and not (
            self.studio_api_url and self.studio_project_id
        ):
            raise ValueError(
                "Studio storage requires studio_api_url and studio_project_id"
            )
        if self.studio_api_url is not None:
            parsed = urlsplit(self.studio_api_url)
            if parsed.scheme not in {"http", "https"} or not parsed.hostname:
                raise ValueError("studio_api_url must be an absolute HTTP(S) URL")
        return self

    @classmethod
    def load(cls, path: Path | str) -> Project:
        """Load a project from its root-level ``hiraku.yml`` file.

        Args:
            path: Path to the project configuration file.

        Returns:
            The project rooted at the configuration file's parent directory.

        Raises:
            hiraku.errors.ValidationError: If the file or its settings are invalid.
        """
        marker = Path(path).expanduser().resolve()
        data = load_yaml_mapping(marker)
        try:
            project = cls(marker.parent, **data)
        except (TypeError, ValueError) as exc:
            raise ValidationError(
                f"Invalid project configuration {marker}: {exc}"
            ) from exc
        if marker.name != "hiraku.yml":
            raise ValidationError(f"Expected hiraku.yml: {marker}")
        return project

    @classmethod
    def discover(cls, start: Path | str | None = None) -> Project:
        """Find the nearest project by searching ``start`` and its parents.

        Args:
            start: Starting directory or file. Defaults to the current directory.

        Returns:
            The nearest discovered project.

        Raises:
            hiraku.errors.ProjectNotFoundError: If no project is found.
        """
        candidate = Path.cwd() if start is None else Path(start)
        candidate = candidate.expanduser().absolute()
        if candidate.is_file():
            if candidate.name == "hiraku.yml":
                return cls.load(candidate)
            candidate = candidate.parent
        for directory in (candidate, *candidate.parents):
            default_marker = directory / "hiraku.yml"
            if default_marker.is_file():
                return cls.load(default_marker)
        raise ProjectNotFoundError(f"No hiraku.yml found from {candidate}")

    @property
    def hiraku_dir(self) -> Path:
        """Return the resolved directory for Hiraku-managed project data."""
        try:
            return _resolve_managed_directory(self.root, self.hiraku_dir_name)
        except ValueError as exc:
            raise ValidationError(str(exc)) from exc

    @property
    def path(self) -> Path:
        """Return the path to the project's root-level ``hiraku.yml`` file."""
        return self.root / "hiraku.yml"

    @property
    def records_dir(self) -> Path:
        """Return the directory containing research record files."""
        return self.hiraku_dir / "records"

    @property
    def vault(self) -> RecordStore:
        """Return the configured filesystem or Studio-backed record collection."""
        if self.storage_backend == "studio":
            token = os.environ.get("HIRAKU_STUDIO_RUNNER_TOKEN")
            if not token:
                raise ValidationError(
                    "HIRAKU_STUDIO_RUNNER_TOKEN is required for collaborative storage"
                )
            from .studio.remote import RemoteVault

            return RemoteVault(
                self.studio_api_url or "",
                self.studio_project_id or "",
                token,
            )
        from .record import Vault

        return Vault(root=self.records_dir)

    @property
    def leaderboards_dir(self) -> Path:
        """Return the directory containing named leaderboards."""
        return self.hiraku_dir / "leaderboards"

    @property
    def workflows_dir(self) -> Path:
        """Return the directory containing installed workflows."""
        return self.hiraku_dir / "workflows"

    @property
    def jobs_dir(self) -> Path:
        """Return the local directory for submission history."""
        return self.state_dir / "jobs"

    @property
    def psij_dir(self) -> Path:
        """Return the local directory for PSI/J launcher and executor files."""
        return self.state_dir / "psij"

    @property
    def state_dir(self) -> Path:
        """Return Hiraku's local operational state directory."""
        return self.root / ".hiraku"

    def to_dict(self) -> dict[str, Any]:
        """Return the persisted project settings."""
        data = {
            "hiraku_dir": self.hiraku_dir_name,
        }
        if self.storage_backend == "studio":
            data.update(
                {
                    "storage": self.storage_backend,
                    "studio_api_url": self.studio_api_url,
                    "studio_project_id": self.studio_project_id,
                }
            )
        return data

    def save(self) -> None:
        """Atomically save the project's settings to its root-level ``hiraku.yml``.

        Raises:
            hiraku.errors.ValidationError: If the configuration cannot be written.
        """
        try:
            atomic_write(self.path, dump_yaml(self.to_dict()))
        except OSError as exc:
            raise ValidationError(
                f"Cannot save configuration at {self.path}: {exc}"
            ) from exc

    @classmethod
    def create(
        cls,
        root: Path | str = ".",
        *,
        install_skill: bool = True,
        install_mcp: bool = True,
        install_subagents: bool = True,
    ) -> Project:
        """Create a project and install its selected resources.

        Args:
            root: Directory to initialize.
            install_skill: Whether to install all included Hiraku skills.
            install_mcp: Whether to add the project MCP server configuration.
            install_subagents: Whether to install the bundled subagents.

        Returns:
            The initialized project.

        Raises:
            hiraku.errors.ProjectExistsError: If ``root`` already has a project.
            hiraku.errors.ValidationError: If settings or resources are invalid.
        """
        root = Path(root).expanduser().resolve()
        if (root / "hiraku.yml").exists():
            raise ProjectExistsError(f"Hiraku project already exists at {root}")
        project = cls(root)
        root.mkdir(parents=True, exist_ok=True)
        project.records_dir.mkdir(parents=True, exist_ok=True)
        project.workflows_dir.mkdir(parents=True, exist_ok=True)
        project.leaderboards_dir.mkdir(parents=True, exist_ok=True)
        project.state_dir.mkdir(parents=True, exist_ok=True)

        with as_file(files("hiraku.resources") / "workflows") as source:
            shutil.copytree(source, project.workflows_dir, dirs_exist_ok=True)

        ignore_path = root / ".gitignore"
        content = ignore_path.read_text() if ignore_path.exists() else ""
        if "/.hiraku/" not in content.splitlines():
            separator = "" if not content or content.endswith("\n") else "\n"
            atomic_write(ignore_path, f"{content}{separator}/.hiraku/\n")

        project.install_agentic_resources(
            install_skill=install_skill,
            install_mcp=install_mcp,
            install_subagents=install_subagents,
        )

        project.save()
        return project

    def update(self) -> None:
        """Install the latest packaged skills, MCP servers, and subagents."""
        self.install_agentic_resources()

    def install_agentic_resources(
        self,
        install_skill: bool = True,
        install_mcp: bool = True,
        install_subagents: bool = True,
    ) -> None:
        """Install packaged resources for supported agent harnesses."""
        install_integrations(
            self.root,
            skills=install_skill,
            mcp=install_mcp,
            subagents=install_subagents,
        )

    def install_skills(self) -> None:
        """Install packaged skills for Codex and Claude Code."""
        install_integrations(
            self.root,
            harnesses=("codex", "claude"),
            mcp=False,
            subagents=False,
        )

    def install_subagents(
        self,
        install_codex: bool = True,
        install_claude: bool = True,
    ) -> None:
        """Install bundled agents for Codex and Claude Code."""
        harnesses = tuple(
            harness
            for harness, enabled in (
                ("codex", install_codex),
                ("claude", install_claude),
            )
            if enabled
        )
        install_integrations(self.root, harnesses=harnesses, skills=False, mcp=False)

    def install_mcp(
        self,
        install_codex: bool = True,
        install_claude: bool = True,
        install_pi: bool = True,
    ) -> None:
        """Register Hiraku's MCP server in selected client configurations."""
        harnesses = tuple(
            harness
            for harness, enabled in (
                ("codex", install_codex),
                ("claude", install_claude),
                ("pi", install_pi),
            )
            if enabled
        )
        install_integrations(
            self.root,
            harnesses=harnesses,
            skills=False,
            subagents=False,
        )
