"""In-process ONNX cross-encoder reranking (``app.services.rag.reranking``).

Off by default (``RAG_RERANK_MODEL`` empty): searches return the exact same
order as vector+keyword ranking. When set, a search over-fetches 4x ``top_k``,
keeps exact-name matches first, reranks the rest, and falls back to vector
order with a warning if the model cannot be fetched or run.
"""

import asyncio
from collections.abc import Sequence
import logging
from pathlib import Path
import sys
import threading
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest

from app.services.rag import reranking
from app.services.rag.config import RAGServiceConfig
from app.services.rag.models import Document, SearchResult
from app.services.rag.reranking import Reranker
from app.services.rag.service import RAGService


def _fake_embedder(texts: list[str], question: bool = False) -> list[list[float]]:
    """Deterministic unit-ish vectors ordered by explicit markers in text."""
    vectors = []
    for text in texts:
        if "close-subject" in text:
            vectors.append([0.95, 0.31])
        elif "near-subject" in text:
            vectors.append([0.90, 0.44])
        elif "medium-subject" in text:
            vectors.append([0.85, 0.53])
        elif "true-answer" in text:
            vectors.append([0.75, 0.66])
        elif question:
            vectors.append([1.0, 0.0])
        else:
            vectors.append([0.50, 0.87])
    return vectors


def _make_service(
    tmp_path: Path, rerank_model: str = "", scorer: Any = None
) -> RAGService:
    config = RAGServiceConfig(
        persist_directory=str(tmp_path / "chromadb"),
        chunk_size=500,
        chunk_overlap=50,
        default_top_k=2,
        rerank_model=rerank_model,
    )
    service = RAGService(config)
    service.vectorstore._create_embedding_function = (  # type: ignore[method-assign]
        lambda key: _fake_embedder
    )
    if scorer is not None:
        service.reranker = Reranker(
            model=rerank_model,
            cache_dir=config.model_cache_dir,
            scorer=scorer,
        )
    return service


async def _seed_docs(service: RAGService, collection: str = "docs") -> None:
    docs = [
        Document(
            content="close-subject: general overview without the answer",
            metadata={"source": "/docs/overview.md", "start_line": 1},
        ),
        Document(
            content="near-subject: another nearby topic",
            metadata={"source": "/docs/nearby.md", "start_line": 1},
        ),
        Document(
            content="medium-subject: background notes",
            metadata={"source": "/docs/notes.md", "start_line": 1},
        ),
        Document(
            content="true-answer: exact explanation answering the question",
            metadata={"source": "/docs/answer.md", "start_line": 1},
        ),
        Document(
            content="unrelated filler far away from query",
            metadata={"source": "/docs/filler.md", "start_line": 1},
        ),
    ]
    await service.vectorstore.add_documents(
        docs, collection, metadata_fields=["source", "start_line"]
    )


async def test_setting_empty_returns_identical_order_to_vector_search(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With ``RAG_RERANK_MODEL`` empty, results match ``vectorstore.search``
    exactly and never load or run the reranker."""
    service = _make_service(tmp_path, rerank_model="")
    await _seed_docs(service)

    called: list[str] = []
    monkeypatch.setattr(
        reranking, "_score_sync", lambda *args: called.append("scored") or []
    )

    via_service = await service.search("what is the answer?", "docs", top_k=2)
    via_store = await service.vectorstore.search("what is the answer?", "docs", top_k=2)

    assert via_service == via_store
    assert [r.metadata["source"] for r in via_service] == [
        "/docs/overview.md",
        "/docs/nearby.md",
    ]
    assert called == []


async def test_reranking_overfetches_4x_and_reorders_results(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With reranking enabled, search fetches 4x ``top_k`` chunks, scores
    each against the query, and returns the top ``top_k`` in reranked order."""
    service = _make_service(
        tmp_path,
        rerank_model="cross-encoder/ms-marco-MiniLM-L6-v2",
        scorer=lambda q, texts: [10.0 if "true-answer" in t else -1.0 for t in texts],
    )
    await _seed_docs(service)

    asked_n_results: list[int] = []
    orig_open = service.vectorstore._open

    async def spy_open(name: str) -> Any:
        col = await orig_open(name)
        orig_query = col.query

        def wrapped_query(**kwargs: Any) -> Any:
            if "where_document" not in kwargs:
                asked_n_results.append(kwargs["n_results"])
            return orig_query(**kwargs)

        monkeypatch.setattr(col, "query", wrapped_query)
        return col

    monkeypatch.setattr(service.vectorstore, "_open", spy_open)

    results = await service.search("what is the answer?", "docs", top_k=2)

    assert asked_n_results == [8]
    assert [r.metadata["source"] for r in results] == [
        "/docs/answer.md",
        "/docs/overview.md",
    ]
    assert [r.rank for r in results] == [1, 2]


async def test_exact_name_matches_stay_first_while_rest_reranked(
    tmp_path: Path,
) -> None:
    """A chunk holding a spelled-out code name stays ahead of semantic hits
    even with a lower cross-encoder score; reranking orders the rest."""
    service = _make_service(
        tmp_path,
        rerank_model="cross-encoder/ms-marco-MiniLM-L6-v2",
        scorer=lambda q, texts: [
            10.0 if "true-answer" in t else (0.1 if "placeDropdown" in t else 1.0)
            for t in texts
        ],
    )
    docs = [
        Document(
            content="close-subject: general UI discussion",
            metadata={"source": "/docs/ui.md", "start_line": 1},
        ),
        Document(
            content="true-answer: dropdown positioning guide",
            metadata={"source": "/docs/guide.md", "start_line": 1},
        ),
        Document(
            content="unrelated filler containing def placeDropdown(): pass",
            metadata={"source": "/docs/code.py", "start_line": 1},
        ),
    ]
    await service.vectorstore.add_documents(
        docs, "docs", metadata_fields=["source", "start_line"]
    )

    results = await service.search("where is placeDropdown defined?", "docs", top_k=3)

    assert [r.metadata["source"] for r in results] == [
        "/docs/code.py",
        "/docs/guide.md",
        "/docs/ui.md",
    ]
    assert results[0].matched == ["placeDropdown"]
    assert [r.rank for r in results] == [1, 2, 3]


async def test_reranker_failure_logs_warning_and_falls_back(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """If model fetch, load, or inference fails, search logs a warning and
    returns the vector order without failing."""

    def broken_scorer(query: str, texts: list[str]) -> list[float]:
        raise RuntimeError("ONNX session failed")

    service = _make_service(
        tmp_path,
        rerank_model="cross-encoder/ms-marco-MiniLM-L6-v2",
        scorer=broken_scorer,
    )
    await _seed_docs(service)

    with caplog.at_level(logging.WARNING):
        results = await service.search("what is the answer?", "docs", top_k=2)

    assert [r.metadata["source"] for r in results] == [
        "/docs/overview.md",
        "/docs/nearby.md",
    ]
    assert [r.rank for r in results] == [1, 2]
    assert "rag.rerank.failed" in caplog.text


async def test_search_scoped_reranks_once_over_merged_results(
    tmp_path: Path,
) -> None:
    """Multi-collection ``search_scoped`` fetches candidates from each
    collection and invokes the reranker once over the merged results."""
    calls: list[list[str]] = []

    def spy_scorer(query: str, texts: list[str]) -> list[float]:
        calls.append(list(texts))
        return [10.0 if "true-answer" in t else 1.0 for t in texts]

    service = _make_service(
        tmp_path,
        rerank_model="cross-encoder/ms-marco-MiniLM-L6-v2",
        scorer=spy_scorer,
    )
    await service.vectorstore.add_documents(
        [
            Document(
                content="close-subject: from kb one",
                metadata={"source": "/kb1/overview.md", "start_line": 1},
            )
        ],
        "kb1",
        metadata_fields=["source", "start_line"],
    )
    await service.vectorstore.add_documents(
        [
            Document(
                content="true-answer: from kb two",
                metadata={"source": "/kb2/answer.md", "start_line": 1},
            )
        ],
        "kb2",
        metadata_fields=["source", "start_line"],
    )

    results = await service.search_scoped(
        "what is the answer?", allowed_collections=["kb1", "kb2"], top_k=2
    )

    assert len(calls) == 1
    assert [r.metadata["source"] for r in results] == [
        "/kb2/answer.md",
        "/kb1/overview.md",
    ]
    assert [r.rank for r in results] == [1, 2]


@pytest.mark.parametrize("with_type_ids", [True, False])
async def test_onnx_reranker_loads_once_with_cache_and_token_off_event_loop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, with_type_ids: bool
) -> None:
    """In-process ONNX path downloads ``onnx/model.onnx`` and
    ``tokenizer.json`` once into ``RAG_MODEL_CACHE_DIR`` with ``HF_TOKEN``,
    caches the session per process, and runs off the event loop."""
    reranking._MODELS.clear()
    downloads: list[tuple[str, str, str | None, str | None]] = []
    sessions_built: list[tuple[str, list[str]]] = []
    run_threads: list[int] = []

    def fake_download(
        repo_id: str,
        filename: str,
        *,
        cache_dir: str | None = None,
        token: str | None = None,
    ) -> str:
        downloads.append((repo_id, filename, cache_dir, token))
        target = tmp_path / filename.replace("/", "_")
        target.write_text("{}")
        return str(target)

    class FakeEncoding:
        def __init__(self, idx: int) -> None:
            self.ids = [101, idx + 1, 102]
            self.attention_mask = [1, 1, 1]
            self.type_ids = [0, 0, 1]

    class FakeTokenizer:
        truncation = None
        padding = None

        @classmethod
        def from_file(cls, path: str) -> "FakeTokenizer":
            return cls()

        def enable_truncation(self, max_length: int) -> None:
            self.truncation = {"max_length": max_length}

        def token_to_id(self, token: str) -> int | None:
            return 0 if token == "[PAD]" else None

        def enable_padding(self, pad_id: int, pad_token: str) -> None:
            self.padding = {"pad_id": pad_id, "pad_token": pad_token}

        def encode_batch(self, pairs: Sequence[tuple[str, str]]) -> list[FakeEncoding]:
            return [FakeEncoding(i) for i, _ in enumerate(pairs)]

    class FakeSessionOptions:
        intra_op_num_threads: int = 0
        inter_op_num_threads: int = 0

    class FakeInferenceSession:
        def __init__(
            self,
            path: str,
            sess_options: Any = None,
            providers: list[str] | None = None,
        ) -> None:
            sessions_built.append((path, list(providers or [])))

        def get_inputs(self) -> list[SimpleNamespace]:
            names = ["input_ids", "attention_mask"]
            if with_type_ids:
                names.append("token_type_ids")
            return [SimpleNamespace(name=n) for n in names]

        def run(self, _: Any, feed: dict[str, Any]) -> list[np.ndarray]:
            run_threads.append(threading.get_ident())
            assert ("token_type_ids" in feed) is with_type_ids
            # Score second item higher than first.
            n = len(feed["input_ids"])
            return [np.array([[float(i)] for i in range(n)], dtype=np.float32)]

    monkeypatch.setitem(
        sys.modules, "huggingface_hub", SimpleNamespace(hf_hub_download=fake_download)
    )
    monkeypatch.setitem(
        sys.modules, "tokenizers", SimpleNamespace(Tokenizer=FakeTokenizer)
    )
    monkeypatch.setitem(
        sys.modules,
        "onnxruntime",
        SimpleNamespace(
            SessionOptions=FakeSessionOptions,
            InferenceSession=FakeInferenceSession,
        ),
    )

    async def fake_secret(name: str) -> str | None:
        return "hf_test_token" if name == "HF_TOKEN" else None

    monkeypatch.setattr(reranking.secrets, "get", fake_secret)

    model_name = f"cross-encoder/fake-{'bert' if with_type_ids else 'roberta'}"
    reranker = Reranker(model=model_name, cache_dir=str(tmp_path / "cache"))
    items = [
        SearchResult(content="first", metadata={"source": "a.md"}, score=0.9, rank=1),
        SearchResult(content="second", metadata={"source": "b.md"}, score=0.5, rank=2),
    ]

    main_thread = threading.get_ident()
    first_run = await reranker.rerank("query", [i.model_copy() for i in items], 2)
    second_run = await reranker.rerank("query", [i.model_copy() for i in items], 2)

    assert [r.metadata["source"] for r in first_run] == ["b.md", "a.md"]
    assert [r.metadata["source"] for r in second_run] == ["b.md", "a.md"]
    assert len(downloads) == 2
    assert {f for _, f, _, _ in downloads} == {"onnx/model.onnx", "tokenizer.json"}
    assert all(
        c == str(tmp_path / "cache") and t == "hf_test_token"
        for _, _, c, t in downloads
    )
    assert len(sessions_built) == 1
    assert sessions_built[0][1] == ["CPUExecutionProvider"]
    assert all(tid != main_thread for tid in run_threads)
    # Concurrent calls still reuse the single loaded session.
    await asyncio.gather(
        reranker.rerank("q", [i.model_copy() for i in items], 2),
        reranker.rerank("q", [i.model_copy() for i in items], 2),
    )
    assert len(sessions_built) == 1
    reranking._MODELS.clear()


def test_rag_rerank_model_setting_defaults_empty_and_config_reads_it() -> None:
    from app.core.config import Settings
    from app.services.rag.config import get_rag_config

    assert Settings().RAG_RERANK_MODEL == ""
    configured = Settings(RAG_RERANK_MODEL="cross-encoder/ms-marco-MiniLM-L6-v2")
    assert (
        get_rag_config(configured).rerank_model == "cross-encoder/ms-marco-MiniLM-L6-v2"
    )
