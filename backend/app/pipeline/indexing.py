"""Stage 7: chunk the transcript, embed each chunk with Sentence-BERT and index it, so the
verify stage can find the transcript lines behind each claim.

Based on research notebook 04. A chunk is a few consecutive segments, because a single
Whisper segment is often half a sentence. Every chunk remembers the database ids of its
segments, so evidence always points back to real transcript rows (handoff H2).

The index lives in ChromaDB (one collection per meeting). If ChromaDB cannot be reached the
same search runs in memory, so a ChromaDB outage never fails a meeting.
"""

import logging
import os
from dataclasses import dataclass

import numpy as np

log = logging.getLogger(__name__)

EMBED_MODEL = os.environ.get("EMBED_MODEL", "sentence-transformers/all-MiniLM-L6-v2")
CHUNK_SEGMENTS = int(os.environ.get("CHUNK_SEGMENTS", "3"))  # segments per chunk
CHUNK_MAX_CHARS = int(os.environ.get("CHUNK_MAX_CHARS", "700"))
CHROMA_HOST = os.environ.get("CHROMA_HOST", "").strip()
CHROMA_PORT = int(os.environ.get("CHROMA_PORT", "8000"))


@dataclass
class SegmentRow:
    """A saved transcript segment, as the AI stages see it (the H2 shape)."""

    id: int  # TranscriptSegment.id: evidence points here, so it must stay stable
    start: float
    end: float
    speaker: str | None
    text: str

    def line(self) -> str:
        return f"{self.speaker}: {self.text}" if self.speaker else self.text


@dataclass
class Chunk:
    id: str
    text: str
    segment_ids: list[int]
    start: float


@dataclass
class Hit:
    chunk: Chunk
    similarity: float  # cosine similarity, 1 = same meaning. Not a probability.


def make_chunks(segments: list[SegmentRow]) -> list[Chunk]:
    """Overlapping windows of up to CHUNK_SEGMENTS segments. Windows overlap by one segment,
    so a sentence cut across two segments still appears whole in some chunk."""
    chunks: list[Chunk] = []
    step = max(1, CHUNK_SEGMENTS - 1)
    i = 0
    while i < len(segments):
        window = [segments[i]]
        for seg in segments[i + 1 : i + CHUNK_SEGMENTS]:
            if sum(len(s.text) for s in window) + len(seg.text) > CHUNK_MAX_CHARS:
                break
            window.append(seg)
        chunks.append(
            Chunk(
                id=f"c{len(chunks)}",
                text="\n".join(s.line() for s in window),
                segment_ids=[s.id for s in window],
                start=window[0].start,
            )
        )
        if i + len(window) >= len(segments):
            break
        i += min(step, len(window))
    return chunks


_model = None


def get_model():
    global _model
    if _model is None:
        from sentence_transformers import SentenceTransformer  # only the worker has it

        from .cpu import configure_torch

        configure_torch()
        log.info("loading embedding model %s", EMBED_MODEL)
        _model = SentenceTransformer(EMBED_MODEL, device="cpu")
    return _model


def embed(texts: list[str]) -> np.ndarray:
    """Unit-length vectors, so a dot product is the cosine similarity."""
    if not texts:
        return np.zeros((0, 1), dtype=np.float32)
    vectors = get_model().encode(texts, batch_size=32, normalize_embeddings=True, convert_to_numpy=True)
    return np.asarray(vectors, dtype=np.float32)


class _SegmentScores:
    """Both indexes also keep the segments and one vector per segment, so the verify stage
    can build context windows and name the exact lines that match a claim."""

    seg_vectors: dict[int, np.ndarray]
    segments: list[SegmentRow] = []

    def segment_similarity(self, vector: np.ndarray, segment_ids: list[int]) -> dict[int, float]:
        return {i: float(self.seg_vectors[i] @ vector) for i in segment_ids if i in self.seg_vectors}


class MemoryIndex(_SegmentScores):
    def __init__(self, chunks: list[Chunk], vectors: np.ndarray, seg_vectors: dict[int, np.ndarray]):
        self.chunks = chunks
        self.vectors = vectors
        self.seg_vectors = seg_vectors

    def query(self, vector: np.ndarray, k: int) -> list[Hit]:
        if not self.chunks:
            return []
        scores = self.vectors @ vector
        order = np.argsort(-scores)[:k]
        return [Hit(self.chunks[i], float(scores[i])) for i in order]


class ChromaIndex(_SegmentScores):
    def __init__(self, collection, chunks: list[Chunk], seg_vectors: dict[int, np.ndarray]):
        self.collection = collection
        self.by_id = {c.id: c for c in chunks}
        self.seg_vectors = seg_vectors

    def query(self, vector: np.ndarray, k: int) -> list[Hit]:
        if not self.by_id:
            return []
        res = self.collection.query(
            query_embeddings=[vector.tolist()], n_results=min(k, len(self.by_id)), include=["distances"]
        )
        # cosine space: distance = 1 - similarity
        return [Hit(self.by_id[cid], 1.0 - float(d)) for cid, d in zip(res["ids"][0], res["distances"][0])]


def _chroma_index(meeting_id: int, chunks: list[Chunk], vectors: np.ndarray, seg_vectors) -> ChromaIndex:
    import chromadb

    client = chromadb.HttpClient(host=CHROMA_HOST, port=CHROMA_PORT)
    name = f"meeting_{meeting_id}"
    try:  # a retried job starts from a clean collection
        client.delete_collection(name)
    except Exception:
        pass
    collection = client.create_collection(name, metadata={"hnsw:space": "cosine"})
    if chunks:
        collection.add(
            ids=[c.id for c in chunks],
            embeddings=vectors.tolist(),
            documents=[c.text for c in chunks],
            metadatas=[
                {"segment_ids": ",".join(map(str, c.segment_ids)), "start": c.start} for c in chunks
            ],
        )
    return ChromaIndex(collection, chunks, seg_vectors)


def build_index(meeting_id: int, segments: list[SegmentRow]):
    """The whole stage. Returns an object with .query(vector, k) -> list[Hit]."""
    chunks = make_chunks(segments)
    vectors = embed([c.text for c in chunks])
    seg_vectors = dict(zip([s.id for s in segments], embed([s.text for s in segments])))
    log.info("meeting %s: %d chunks embedded", meeting_id, len(chunks))
    index = None
    if CHROMA_HOST:
        try:
            index = _chroma_index(meeting_id, chunks, vectors, seg_vectors)
        except Exception:
            log.exception("ChromaDB unavailable, searching in memory instead")
    if index is None:
        index = MemoryIndex(chunks, vectors, seg_vectors)
    index.segments = list(segments)
    return index
