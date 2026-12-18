"""Process configuration. Repository files never supply settings or credentials."""

import os
import sys
import warnings
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.indexing.snapshot import Limits

RETIRED_PREFIXES = (
    "embedding_",
    "mojo_",
    "semantic_",
    "max_semantic_",
    "hybrid_",
    "lexical_",
    "bm25_",
    "graph_",
)
RETIRED_FIELDS = {
    "retrieval_config_name",
    "max_lexical_documents_ranked",
    "max_chunks_per_file",
    "default_max_snippet_chars",
}


def default_data_directory() -> Path:
    if sys.platform == "darwin":
        return Path.home() / "Library/Application Support/FireLens/indexes"
    base = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share"))
    return base / "firelens" / "indexes"


class Settings(BaseModel):
    model_config = ConfigDict(
        extra="forbid", validate_default=True, hide_input_in_errors=True
    )

    data_dir: Path = Field(default_factory=default_data_directory)
    allowed_roots: list[Path] = Field(default_factory=lambda: [Path.cwd()])
    graph_provider: Literal["graphify", "python"] = "graphify"
    graph_timeout: float = Field(default=180, ge=1, le=1800)
    max_file_size_bytes: int = Field(default=1_000_000, ge=1, le=8_000_000)
    max_repository_files: int = Field(default=10_000, ge=1, le=100_000)
    max_walk_entries: int = Field(default=100_000, ge=1, le=1_000_000)
    max_repository_bytes: int = Field(default=128 * 1024 * 1024, ge=1, le=1024**3)
    max_fuzzy_candidates: int = Field(default=512, ge=1, le=512)
    fuzzy_threshold: float = Field(default=0.65, ge=0, le=1)
    max_top_k: int = Field(default=20, ge=5, le=20)
    max_snippet_chars: int = Field(default=32_000, ge=12_000, le=32_000)
    max_total_snippet_chars: int = Field(default=64_000, ge=1, le=64_000)
    mcp_profile: Literal["compact", "compat"] = "compact"
    reuse: bool = False
    recipient: str = Field(default="local", min_length=1, max_length=128)

    @property
    def limits(self) -> Limits:
        return Limits(
            self.max_file_size_bytes,
            self.max_repository_files,
            self.max_walk_entries,
            self.max_repository_bytes,
        )

    @field_validator("data_dir", mode="before")
    @classmethod
    def normalize_data_dir(cls, value) -> Path:
        return Path(value).expanduser().resolve()

    @field_validator("allowed_roots", mode="before")
    @classmethod
    def parse_allowed_roots(cls, value) -> list[Path]:
        roots = value.split(os.pathsep) if isinstance(value, str) else list(value)
        paths = [
            Path(root).expanduser().resolve() for root in roots if str(root).strip()
        ]
        if not paths:
            raise ValueError("Specify at least one allowed root")
        return paths

    @model_validator(mode="before")
    @classmethod
    def process_settings(cls, values):
        """Load only declared FIRELENS_ variables. Explicit arguments take priority."""
        if not isinstance(values, dict):
            return values
        options = {}
        retired = []
        for key in os.environ:
            prefix, _, field = key.lower().partition("_")
            if prefix != "firelens":
                continue
            if field in cls.model_fields:
                options[field] = os.environ[key]
            elif field in RETIRED_FIELDS or field.startswith(RETIRED_PREFIXES):
                retired.append(key)
        if retired:
            warnings.warn(
                "Remove retired FireLens v1 settings: " + ", ".join(sorted(retired)),
                stacklevel=2,
            )
        options.update(values)
        # Accept the explicit v1 opt-out, but never allow a configuration file.
        if options.get("_env_file") is None:
            options.pop("_env_file", None)
        return options
