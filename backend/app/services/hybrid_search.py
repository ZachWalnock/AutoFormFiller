from __future__ import annotations

import hashlib
import json
import math
import os
import re
import subprocess
from collections import Counter
from dataclasses import asdict, dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal, Protocol, Sequence

from dotenv import load_dotenv
from openai import OpenAI
from pypdf import PdfReader


ROOT = Path(__file__).resolve().parents[3]
INPUT_DIR = ROOT / "permit" / "input"
EMBEDDING_CACHE_DIR = ROOT / ".cache" / "embeddings"

load_dotenv(ROOT / ".env")

SearchMode = Literal["hybrid", "lexical", "semantic"]
TOKEN_PATTERN = re.compile(r"[a-z0-9]+")


class EmbeddingClient(Protocol):
    model: str

    def embed_texts(self, texts: Sequence[str]) -> list[list[float]]:
        ...


@dataclass(frozen=True)
class SearchChunk:
    id: str
    document_name: str
    path: str
    title: str
    section: str
    text: str
    order: int
    token_count: int


@dataclass(frozen=True)
class SearchResult:
    chunk_id: str
    document_name: str
    path: str
    title: str
    section: str
    excerpt: str
    order: int
    lexical_score: float
    semantic_score: float
    hybrid_score: float
    matched_terms: list[str]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _normalize_whitespace(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\xa0", " ")
    lines = [re.sub(r"\s+", " ", line).strip() for line in text.splitlines()]
    return "\n".join(lines)


def _tokenize(text: str) -> list[str]:
    return TOKEN_PATTERN.findall(text.lower())


def _is_heading(paragraph: str) -> bool:
    if len(paragraph) > 100:
        return False

    alpha = [char for char in paragraph if char.isalpha()]
    if not alpha:
        return False

    uppercase_ratio = sum(char.isupper() for char in alpha) / len(alpha)
    return uppercase_ratio > 0.8 or paragraph.endswith(":")


def _split_paragraphs(text: str) -> list[str]:
    paragraphs: list[str] = []
    buffer: list[str] = []

    for raw_line in _normalize_whitespace(text).splitlines():
        line = raw_line.strip()
        if not line:
            if buffer:
                paragraphs.append(" ".join(buffer).strip())
                buffer = []
            continue
        buffer.append(line)

    if buffer:
        paragraphs.append(" ".join(buffer).strip())

    return [paragraph for paragraph in paragraphs if paragraph]


def _split_long_paragraph(paragraph: str, max_chars: int) -> list[str]:
    if len(paragraph) <= max_chars:
        return [paragraph]

    sentences = re.split(r"(?<=[.!?])\s+", paragraph)
    segments: list[str] = []
    current = ""

    for sentence in sentences:
        test = f"{current} {sentence}".strip()
        if current and len(test) > max_chars:
            segments.append(current)
            current = sentence
        else:
            current = test

    if current:
        segments.append(current)

    return segments


def _hash_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


class OpenAIEmbeddingClient:
    def __init__(
        self,
        api_key: str | None = None,
        model: str = "text-embedding-3-small",
        cache_dir: Path = EMBEDDING_CACHE_DIR,
    ) -> None:
        self.model = model
        self._api_key = api_key or os.getenv("OPENAI_API_KEY")
        if not self._api_key:
            raise RuntimeError("OPENAI_API_KEY is not configured.")
        self._client = OpenAI(api_key=self._api_key)
        self._cache_dir = cache_dir / model
        self._cache_dir.mkdir(parents=True, exist_ok=True)

    def _cache_path(self, text: str) -> Path:
        return self._cache_dir / f"{_hash_text(text)}.json"

    def _read_cache(self, text: str) -> list[float] | None:
        path = self._cache_path(text)
        if not path.exists():
            return None
        payload = json.loads(path.read_text(encoding="utf-8"))
        return payload["embedding"]

    def _write_cache(self, text: str, embedding: list[float]) -> None:
        path = self._cache_path(text)
        payload = {
            "model": self.model,
            "text_hash": _hash_text(text),
            "embedding": embedding,
        }
        path.write_text(json.dumps(payload), encoding="utf-8")

    def embed_texts(self, texts: Sequence[str]) -> list[list[float]]:
        cached: list[list[float] | None] = [self._read_cache(text) for text in texts]
        missing = [text for text, embedding in zip(texts, cached) if embedding is None]

        if missing:
            response = self._client.embeddings.create(model=self.model, input=list(missing))
            for text, item in zip(missing, response.data):
                self._write_cache(text, item.embedding)

            cached = [self._read_cache(text) for text in texts]

        return [embedding for embedding in cached if embedding is not None]


class HybridSearchService:
    def __init__(self, corpus_dir: Path = INPUT_DIR, embedder: EmbeddingClient | None = None) -> None:
        self._corpus_dir = corpus_dir
        self._embedder = embedder
        self._chunks: list[SearchChunk] | None = None
        self._chunk_term_frequencies: dict[str, Counter[str]] = {}
        self._document_frequencies: Counter[str] = Counter()
        self._average_chunk_length = 0.0
        self._chunk_embeddings: dict[str, list[float]] = {}

    @property
    def semantic_enabled(self) -> bool:
        return self._embedder is not None

    @property
    def embedding_model(self) -> str | None:
        return self._embedder.model if self._embedder is not None else None

    def _extract_text(self, path: Path) -> str:
        suffix = path.suffix.lower()

        if suffix == ".txt":
            return path.read_text(encoding="utf-8")

        if suffix == ".pdf":
            reader = PdfReader(str(path))
            return "\n\n".join((page.extract_text() or "") for page in reader.pages)

        if suffix in {".doc", ".docx", ".rtf", ".html"}:
            return subprocess.check_output(
                ["textutil", "-convert", "txt", "-stdout", str(path)],
                cwd=ROOT,
                text=True,
            )

        return path.read_text(encoding="utf-8")

    def _chunk_document(self, path: Path) -> list[SearchChunk]:
        text = self._extract_text(path)
        paragraphs = _split_paragraphs(text)

        if not paragraphs:
            return []

        chunks: list[SearchChunk] = []
        heading = path.stem.replace("_", " ").title()
        current_parts: list[str] = []
        current_chars = 0
        order = 0
        max_chars = 900

        def flush() -> None:
            nonlocal current_parts, current_chars, order
            if not current_parts:
                return
            chunk_text = "\n\n".join(current_parts)
            chunk_id = f"{path.name}:{order}"
            chunks.append(
                SearchChunk(
                    id=chunk_id,
                    document_name=path.name,
                    path=str(path),
                    title=path.stem.replace("_", " ").title(),
                    section=heading,
                    text=chunk_text,
                    order=order,
                    token_count=len(_tokenize(chunk_text)),
                )
            )
            order += 1
            current_parts = []
            current_chars = 0

        for paragraph in paragraphs:
            if _is_heading(paragraph):
                flush()
                heading = paragraph.rstrip(":")
                continue

            for segment in _split_long_paragraph(paragraph, max_chars):
                projected = current_chars + len(segment)
                if current_parts and projected > max_chars:
                    flush()
                current_parts.append(segment)
                current_chars += len(segment)

        flush()
        return chunks

    def _ensure_chunks(self) -> list[SearchChunk]:
        if self._chunks is not None:
            return self._chunks

        chunks: list[SearchChunk] = []
        self._chunk_term_frequencies = {}
        self._document_frequencies = Counter()
        total_length = 0

        for path in sorted(self._corpus_dir.iterdir()):
            if not path.is_file():
                continue
            document_chunks = self._chunk_document(path)
            chunks.extend(document_chunks)

            for chunk in document_chunks:
                tokens = _tokenize(chunk.text)
                frequencies = Counter(tokens)
                self._chunk_term_frequencies[chunk.id] = frequencies
                self._document_frequencies.update(frequencies.keys())
                total_length += len(tokens)

        self._chunks = chunks
        self._average_chunk_length = total_length / len(chunks) if chunks else 0.0
        return chunks

    def _bm25_score(self, query_tokens: list[str], chunk: SearchChunk) -> tuple[float, list[str]]:
        total_chunks = len(self._ensure_chunks())
        frequencies = self._chunk_term_frequencies[chunk.id]
        score = 0.0
        matched_terms: list[str] = []

        if total_chunks == 0 or self._average_chunk_length == 0:
            return score, matched_terms

        k1 = 1.5
        b = 0.75

        for token in query_tokens:
            if token not in frequencies:
                continue

            matched_terms.append(token)
            df = self._document_frequencies[token]
            idf = math.log(1 + ((total_chunks - df + 0.5) / (df + 0.5)))
            tf = frequencies[token]
            denominator = tf + k1 * (1 - b + b * (chunk.token_count / self._average_chunk_length))
            score += idf * ((tf * (k1 + 1)) / denominator)

        return score, sorted(set(matched_terms))

    def _cosine_similarity(self, left: Sequence[float], right: Sequence[float]) -> float:
        numerator = sum(a * b for a, b in zip(left, right))
        left_norm = math.sqrt(sum(value * value for value in left))
        right_norm = math.sqrt(sum(value * value for value in right))
        if left_norm == 0 or right_norm == 0:
            return 0.0
        return numerator / (left_norm * right_norm)

    def _ensure_embeddings(self) -> None:
        chunks = self._ensure_chunks()
        if self._embedder is None:
            raise RuntimeError("Semantic search requested but no embedding client is configured.")

        missing_chunks = [chunk for chunk in chunks if chunk.id not in self._chunk_embeddings]
        if not missing_chunks:
            return

        embeddings = self._embedder.embed_texts([chunk.text for chunk in missing_chunks])
        for chunk, embedding in zip(missing_chunks, embeddings):
            self._chunk_embeddings[chunk.id] = embedding

    def index_summary(self) -> dict[str, Any]:
        chunks = self._ensure_chunks()
        return {
            "sourceDir": str(self._corpus_dir),
            "documentCount": len({chunk.document_name for chunk in chunks}),
            "chunkCount": len(chunks),
            "semanticEnabled": self.semantic_enabled,
            "embeddingModel": self.embedding_model,
        }

    def warm_index(self, precompute_embeddings: bool = False) -> dict[str, Any]:
        self._ensure_chunks()
        if precompute_embeddings and self.semantic_enabled:
            self._ensure_embeddings()
        return self.index_summary()

    def search(self, query: str, limit: int = 5, mode: SearchMode = "hybrid") -> list[SearchResult]:
        if not query.strip():
            return []

        chunks = self._ensure_chunks()
        query_tokens = _tokenize(query)
        lexical_raw: dict[str, float] = {}
        matched_lookup: dict[str, list[str]] = {}

        for chunk in chunks:
            lexical_score, matched_terms = self._bm25_score(query_tokens, chunk)
            lexical_raw[chunk.id] = lexical_score
            matched_lookup[chunk.id] = matched_terms

        semantic_raw: dict[str, float] = {chunk.id: 0.0 for chunk in chunks}
        if mode in {"hybrid", "semantic"}:
            self._ensure_embeddings()
            if self._embedder is None:
                raise RuntimeError("Semantic search requested but no embedding client is configured.")
            query_embedding = self._embedder.embed_texts([query])[0]
            for chunk in chunks:
                semantic_raw[chunk.id] = self._cosine_similarity(query_embedding, self._chunk_embeddings[chunk.id])

        lexical_max = max(lexical_raw.values(), default=0.0)
        semantic_max = max(max(semantic_raw.values(), default=0.0), 0.0)
        results: list[SearchResult] = []

        for chunk in chunks:
            lexical_normalized = lexical_raw[chunk.id] / lexical_max if lexical_max > 0 else 0.0
            semantic_positive = max(semantic_raw[chunk.id], 0.0)
            semantic_normalized = semantic_positive / semantic_max if semantic_max > 0 else 0.0

            if mode == "lexical":
                hybrid_score = lexical_normalized
            elif mode == "semantic":
                hybrid_score = semantic_normalized
            else:
                hybrid_score = (0.45 * lexical_normalized) + (0.55 * semantic_normalized)

            if hybrid_score == 0:
                continue

            results.append(
                SearchResult(
                    chunk_id=chunk.id,
                    document_name=chunk.document_name,
                    path=chunk.path,
                    title=chunk.title,
                    section=chunk.section,
                    excerpt=chunk.text[:600],
                    order=chunk.order,
                    lexical_score=round(lexical_raw[chunk.id], 6),
                    semantic_score=round(semantic_raw[chunk.id], 6),
                    hybrid_score=round(hybrid_score, 6),
                    matched_terms=matched_lookup[chunk.id],
                )
            )

        results.sort(
            key=lambda item: (
                -item.hybrid_score,
                -item.semantic_score,
                -item.lexical_score,
                item.document_name,
                item.order,
            )
        )
        return results[:limit]


@lru_cache(maxsize=1)
def get_hybrid_search_service() -> HybridSearchService:
    embedder: EmbeddingClient | None = None
    if os.getenv("OPENAI_API_KEY"):
        embedder = OpenAIEmbeddingClient()
    return HybridSearchService(embedder=embedder)
