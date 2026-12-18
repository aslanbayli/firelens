"""Administrative CLI and compatibility MCP contracts."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

RetrievalKind = Literal["exact", "fuzzy", "lexical", "graph"]
RetrievalMode = Literal["auto", "exact", "fuzzy", "lexical", "graph"]
RETRIEVAL_MODE_OPTIONS = ("auto", "exact", "fuzzy", "lexical", "graph")
RETIRED_MODES = {"semantic", "hybrid_rrf", "hybrid_weighted"}
MIGRATION = "FireLens 2 removed model-based modes and backend selection. Use auto, exact, fuzzy, lexical or graph."


class SearchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    query: str = Field(min_length=1, max_length=2000)
    request_mode: RetrievalMode = "auto"
    top_k: int = Field(default=5, ge=1, le=20)
    path: str | None = Field(default=None, max_length=4096)
    max_snippet_chars: int = Field(default=12_000, ge=1, le=32_000)

    @field_validator("request_mode", mode="before")
    @classmethod
    def check_retired_modes(cls, value):
        if value in RETIRED_MODES:
            raise ValueError(MIGRATION)
        return value


class SearchResult(BaseModel):
    id: str
    result_type: Literal["symbol", "file", "block"]
    file_path: str
    start_line: int
    end_line: int | None
    symbol_name: str | None
    language: str
    snippet: str
    snippet_truncated: bool = False
    mode: RetrievalKind
    evidence: str


class SearchResponse(BaseModel):
    original_query: str
    requested_mode: RetrievalMode
    mode: RetrievalKind
    elapsed_time: float
    ranked_results: list[SearchResult] = Field(max_length=20)
    warnings: list[str] = Field(default_factory=list)


class IndexStatusResponse(BaseModel):
    repository_path: str
    database_path: str
    status: Literal["ready", "missing", "stale", "indexing"]
    index_format_version: str | None = None
    timestamp_of_index: int | None = None
    generation: str | None = None
    provider: str | None = None
    capabilities: dict[str, str] = Field(default_factory=dict)
    file_count: int = 0
    symbol_count: int = 0
    lexical_document_count: int = 0
    graph_node_count: int = 0
    graph_edge_count: int = 0
    reused_ast_count: int = 0
    unresolved_graph_fact_count: int = 0
    added_file_count: int = 0
    changed_file_count: int = 0
    deleted_file_count: int = 0
    changed_paths: Annotated[list[str], Field(max_length=20)] = Field(
        default_factory=list
    )
    warnings: list[str] = Field(default_factory=list)


class IndexRepositoryResponse(IndexStatusResponse):
    elapsed_time: float
    refreshed: bool
