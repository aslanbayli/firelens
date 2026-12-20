"""One local application facade for CLI, MCP and the optional UI."""

from pathlib import Path

from app.core.cancellation import CancellationCallback
from app.core.config import Settings
from app.core.context import ContextRequest, ContextResult
from app.core.coordinator import RepositoryCoordinator
from app.core.models import (
    IndexRepositoryResponse,
    IndexStatusResponse,
    RetrievalMode,
    SearchRequest,
    SearchResponse,
)
from app.core.repositories import RepositoryResolver
from app.indexing.graph_provider import GraphProvider
from app.indexing.indexer import ProgressCallback
from app.indexing.service import IndexService
from app.search.context import ContextService
from app.search.service import SearchService
from app.storage.catalog import IndexCatalog


class FireLensRuntime:
    def __init__(
        self, settings: Settings | None = None, provider: GraphProvider | None = None
    ):
        self.settings = settings or Settings()
        self.resolver = RepositoryResolver(self.settings)
        self.catalog = IndexCatalog(self.resolver)
        self.index_service = IndexService(
            self.settings, self.resolver, RepositoryCoordinator(), provider
        )
        self.search_service = SearchService(self.index_service)
        self.context_service = ContextService(self.index_service)

    def context(
        self,
        request: ContextRequest,
        *,
        as_json: bool = False,
        recipient: str = "api",
        progress_callback: ProgressCallback | None = None,
        cancellation_callback: CancellationCallback | None = None,
    ) -> ContextResult:
        return self.context_service.retrieve(
            request,
            as_json=as_json,
            recipient=recipient,
            progress=progress_callback,
            cancel=cancellation_callback,
        )

    def list_available_indexes(self) -> list[IndexStatusResponse]:
        return self.index_service.list_available_indexes()

    def index_repository(
        self,
        repository_path: str | Path,
        progress_callback: ProgressCallback | None = None,
        cancellation_callback: CancellationCallback | None = None,
    ) -> IndexRepositoryResponse:
        return self.index_service.index_repository(
            repository_path,
            progress_callback=progress_callback,
            cancellation_callback=cancellation_callback,
        )

    def graph(
        self,
        repository_path: str | Path,
        progress_callback: ProgressCallback | None = None,
    ) -> dict:
        repo = self.resolver.resolve(repository_path)
        with self.index_service.current(repo, progress=progress_callback) as reader:
            return {"project": repo.root.name, **reader.visualization()}

    def get_index_status(
        self,
        repository_path: str | Path,
        cancellation_callback: CancellationCallback | None = None,
    ) -> IndexStatusResponse:
        return self.index_service.get_index_status(
            repository_path, cancellation_callback
        )

    def search_code(
        self,
        repository_path: str | Path,
        query: str,
        mode: RetrievalMode = "auto",
        top_k: int = 5,
        path: str | None = None,
        max_snippet_chars: int = 12_000,
        cancellation_callback: CancellationCallback | None = None,
    ) -> SearchResponse:
        request = SearchRequest(
            query=query,
            request_mode=mode,
            top_k=top_k,
            path=path,
            max_snippet_chars=max_snippet_chars,
        )
        return self.search_service.search(
            repository_path, request, cancellation_callback
        )


def build_runtime(
    settings: Settings | None = None, provider: GraphProvider | None = None
) -> FireLensRuntime:
    return FireLensRuntime(settings, provider)
