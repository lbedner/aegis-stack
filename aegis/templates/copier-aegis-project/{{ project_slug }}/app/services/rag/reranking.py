"""In-process ONNX cross-encoder reranking for RAG search results.

Vectors place a chunk near a question by topic; a cross-encoder scores the
question and each candidate chunk together and orders the top ``top_k``.
Off by default (``RAG_RERANK_MODEL`` empty). Runs on ``onnxruntime`` and
``tokenizers`` off the event loop, with no torch or sentence-transformers.
"""

import asyncio
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
import os
import threading
from typing import Any

from app.core import cpus, secrets
from app.core.log import logger

from .models import SearchResult
from .shaping import ranked

RERANK_FETCH_MULTIPLIER = 4
MAX_LENGTH = 512
BATCH_SIZE = 32

Scorer = Callable[[str, list[str]], list[float]]

_DEFERRED: ContextVar[bool] = ContextVar("rag_rerank_deferred", default=False)
_LOAD_LOCK = threading.Lock()
_MODELS: dict[tuple[str, str | None], "_OnnxCrossEncoder"] = {}


class _OnnxCrossEncoder:
    """Loaded ONNX Runtime session + Rust tokenizer for query-passage pairs."""

    def __init__(
        self, session: Any, tokenizer: Any, input_names: frozenset[str]
    ) -> None:
        self.session = session
        self.tokenizer = tokenizer
        self.input_names = input_names

    def score(self, query: str, texts: list[str]) -> list[float]:
        import numpy as np

        scores: list[float] = []
        for at in range(0, len(texts), BATCH_SIZE):
            batch = texts[at : at + BATCH_SIZE]
            encodings = self.tokenizer.encode_batch([(query, text) for text in batch])
            feed: dict[str, Any] = {
                "input_ids": np.array([e.ids for e in encodings], dtype=np.int64),
                "attention_mask": np.array(
                    [e.attention_mask for e in encodings], dtype=np.int64
                ),
            }
            if "token_type_ids" in self.input_names:
                feed["token_type_ids"] = np.array(
                    [e.type_ids for e in encodings], dtype=np.int64
                )
            logits = np.asarray(self.session.run(None, feed)[0], dtype=np.float32)
            if logits.ndim == 0:
                scores.append(float(logits))
            elif logits.ndim == 1:
                scores.extend(float(x) for x in logits)
            else:
                col = 1 if logits.shape[1] >= 2 else 0
                scores.extend(float(x) for x in logits[:, col])
        return scores


def _configure_tokenizer(tokenizer: Any) -> None:
    """Ensure truncation and padding are configured for batched ONNX inference."""
    truncation = getattr(tokenizer, "truncation", None)
    if not truncation or truncation.get("max_length", 0) > MAX_LENGTH:
        tokenizer.enable_truncation(max_length=MAX_LENGTH)
    if getattr(tokenizer, "padding", None) is None:
        pad_id = tokenizer.token_to_id("[PAD]")
        pad_token = "[PAD]"
        if pad_id is None:
            pad_id = tokenizer.token_to_id("<pad>")
            pad_token = "<pad>" if pad_id is not None else "[PAD]"
        tokenizer.enable_padding(pad_id=pad_id or 0, pad_token=pad_token)


def _load_model(
    model: str, cache_dir: str | None, token: str | None
) -> _OnnxCrossEncoder:
    """Download ``onnx/model.onnx`` and ``tokenizer.json`` and build the session."""
    os.environ.setdefault("HF_HUB_DISABLE_PROGRESS_BARS", "1")
    from huggingface_hub import hf_hub_download
    import onnxruntime
    from tokenizers import Tokenizer

    model_path = hf_hub_download(
        repo_id=model,
        filename="onnx/model.onnx",
        cache_dir=cache_dir,
        token=token or None,
    )
    tokenizer_path = hf_hub_download(
        repo_id=model,
        filename="tokenizer.json",
        cache_dir=cache_dir,
        token=token or None,
    )
    tokenizer = Tokenizer.from_file(tokenizer_path)
    _configure_tokenizer(tokenizer)

    options = onnxruntime.SessionOptions()
    options.intra_op_num_threads = cpus.spare_one()
    options.inter_op_num_threads = 1
    session = onnxruntime.InferenceSession(
        model_path, sess_options=options, providers=["CPUExecutionProvider"]
    )
    input_names = frozenset(inp.name for inp in session.get_inputs())
    logger.debug("rag.reranker.loaded", model=model, cache_dir=cache_dir)
    return _OnnxCrossEncoder(
        session=session, tokenizer=tokenizer, input_names=input_names
    )


def _get_model(
    model: str, cache_dir: str | None, token: str | None
) -> _OnnxCrossEncoder:
    """Return the process-cached cross-encoder, loading once under a lock."""
    key = (model, cache_dir)
    with _LOAD_LOCK:
        loaded = _MODELS.get(key)
        if loaded is None:
            loaded = _load_model(model, cache_dir, token)
            _MODELS[key] = loaded
        return loaded


def _score_sync(
    model: str,
    cache_dir: str | None,
    token: str | None,
    query: str,
    texts: list[str],
) -> list[float]:
    return _get_model(model, cache_dir, token).score(query, texts)


class Reranker:
    """Optional cross-encoder reranker coordinating over-fetch and ordering."""

    def __init__(
        self,
        model: str = "",
        cache_dir: str | None = None,
        scorer: Scorer | None = None,
    ) -> None:
        self.model = model.strip()
        self.cache_dir = cache_dir
        self._scorer = scorer

    @property
    def enabled(self) -> bool:
        return bool(self.model)

    @property
    def active(self) -> bool:
        return self.enabled and not _DEFERRED.get()

    @contextmanager
    def defer(self) -> Iterator[None]:
        """Defer per-collection reranking so ``search_scoped`` reranks once."""
        token = _DEFERRED.set(True)
        try:
            yield
        finally:
            _DEFERRED.reset(token)

    def fetch_k(self, top_k: int) -> int | None:
        """Candidate count for ``VectorStoreManager.search`` (None = default)."""
        if self.active:
            return top_k * RERANK_FETCH_MULTIPLIER
        if self.enabled and _DEFERRED.get():
            return top_k
        return None

    def candidate_k(self, top_k: int) -> int:
        """Per-collection candidate count for ``search_scoped``."""
        return top_k * RERANK_FETCH_MULTIPLIER if self.enabled else top_k

    async def order(
        self, query: str, results: list[SearchResult], top_k: int
    ) -> list[SearchResult]:
        """Rerank ``results`` when active; return unchanged when off or deferred."""
        if not self.active:
            return results
        return await self.rerank(query, results, top_k)

    async def rerank(
        self, query: str, results: list[SearchResult], top_k: int
    ) -> list[SearchResult]:
        """Keep exact-name matches first, rerank the rest, degrade gracefully."""
        if not self.enabled or not results:
            return results[:top_k]

        exact = ranked(r for r in results if r.matched)
        semantic = [r for r in results if not r.matched]
        if len(exact) >= top_k or len(semantic) < 2:
            ordered = (exact + semantic)[:top_k]
            return _with_ranks(ordered)

        try:
            texts = [r.content for r in semantic]
            if self._scorer is not None:
                scores = await asyncio.to_thread(self._scorer, query, texts)
            else:
                token = await secrets.get("HF_TOKEN")
                scores = await asyncio.to_thread(
                    _score_sync, self.model, self.cache_dir, token, query, texts
                )
            if len(scores) != len(semantic):
                raise ValueError(
                    f"Expected {len(semantic)} rerank scores, got {len(scores)}"
                )
            reordered = [
                item
                for _, (_, item) in sorted(
                    zip(scores, enumerate(semantic), strict=True),
                    key=lambda pair: (-pair[0], pair[1][0]),
                )
            ]
            ordered = (exact + reordered)[:top_k]
        except Exception as e:
            logger.warning("rag.rerank.failed", model=self.model, error=str(e))
            ordered = (exact + semantic)[:top_k]

        return _with_ranks(ordered)


def _with_ranks(results: list[SearchResult]) -> list[SearchResult]:
    for rank, result in enumerate(results, 1):
        result.rank = rank
    return results
