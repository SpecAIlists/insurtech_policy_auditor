from __future__ import annotations

import hashlib
import math
import re
from pathlib import Path
from typing import Any

from app.config import BASE_DIR, get_settings

TOKEN_RE = re.compile(r"[a-zа-яё0-9]{2,}", re.I)
DIMENSIONS = 384


def _tokens(text: str) -> list[str]:
    return [t.lower() for t in TOKEN_RE.findall(text)]


def _hash_embedding(text: str) -> list[float]:
    vector = [0.0] * DIMENSIONS
    tokens = _tokens(text)
    for token in tokens:
        digest = hashlib.blake2b(token.encode('utf-8'), digest_size=8).digest()
        value = int.from_bytes(digest[:4], 'little') % DIMENSIONS
        sign = 1.0 if digest[4] % 2 == 0 else -1.0
        vector[value] += sign
    norm = math.sqrt(sum(v * v for v in vector)) or 1.0
    return [v / norm for v in vector]


def _cosine(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b))


def _split_markdown(content: str, max_chars: int = 950) -> list[str]:
    paras = [p.strip() for p in re.split(r"\n\s*\n", content) if p.strip()]
    chunks: list[str] = []
    buf = ""
    for para in paras:
        if len(buf) + len(para) + 2 > max_chars and buf:
            chunks.append(buf)
            buf = para
        else:
            buf = f"{buf}\n\n{para}".strip()
    if buf:
        chunks.append(buf)
    return chunks


class KnowledgeBase:
    """Persisted Chroma RAG with a dependency-free local fallback.

    Hash embeddings keep setup lightweight/offline. For production, swap this function for
    a provider embedding model and rebuild the collection.
    """

    def __init__(self) -> None:
        self.documents: list[dict[str, Any]] = []
        self.collection = None
        self.chroma_client = None
        self.backend = "local"
        self._load_files()
        self._init_chroma()

    def _load_files(self) -> None:
        knowledge_dir = BASE_DIR / 'data' / 'knowledge'
        for path in sorted(knowledge_dir.glob('*.md')):
            content = path.read_text(encoding='utf-8')
            title_match = re.search(r"^#\s+(.+)$", content, re.M)
            title = title_match.group(1).strip() if title_match else path.stem
            url_match = re.search(r"https?://[^\s)]+", content)
            url = url_match.group(0).rstrip('.,') if url_match else ""
            for index, chunk in enumerate(_split_markdown(content)):
                doc_id = hashlib.sha1(f"{path.name}:{index}:{chunk}".encode('utf-8')).hexdigest()
                self.documents.append({
                    "id": doc_id,
                    "text": chunk,
                    "source": title,
                    "url": url,
                    "file": path.name,
                    "chunk": index,
                })

    def _init_chroma(self) -> None:
        try:
            import chromadb
            settings = get_settings()
            Path(settings.chroma_dir).mkdir(parents=True, exist_ok=True)
            self.chroma_client = chromadb.PersistentClient(path=settings.chroma_dir)
            self.collection = self.chroma_client.get_or_create_collection(
                name="insurance_public_materials",
                metadata={"hnsw:space": "cosine"},
            )
            if self.documents:
                self.collection.upsert(
                    ids=[d['id'] for d in self.documents],
                    documents=[d['text'] for d in self.documents],
                    metadatas=[{k: d[k] for k in ('source', 'url', 'file', 'chunk')} for d in self.documents],
                    embeddings=[_hash_embedding(d['text']) for d in self.documents],
                )
            self.backend = "chromadb"
        except Exception:
            # Keep the app usable when Chroma is not installed or its local store is unavailable.
            self.collection = None
            self.backend = "local"

    def search(self, query: str, top_k: int = 4) -> list[dict[str, Any]]:
        if not query.strip() or not self.documents:
            return []
        if self.collection is not None:
            try:
                result = self.collection.query(
                    query_embeddings=[_hash_embedding(query)],
                    n_results=min(top_k, len(self.documents)),
                    include=['documents', 'metadatas', 'distances'],
                )
                output = []
                ids = result.get('ids', [[]])[0]
                docs = result.get('documents', [[]])[0]
                metas = result.get('metadatas', [[]])[0]
                distances = result.get('distances', [[]])[0]
                for doc_id, doc, meta, distance in zip(ids, docs, metas, distances):
                    output.append({
                        "id": doc_id, "text": doc, "source": meta.get('source', 'Материал'),
                        "url": meta.get('url', ''), "score": round(1 - float(distance), 3),
                    })
                return output
            except Exception:
                pass

        q_tokens = set(_tokens(query))
        scored = []
        for doc in self.documents:
            tokens = _tokens(doc['text'])
            d_tokens = set(tokens)
            overlap = len(q_tokens & d_tokens) / max(1, len(q_tokens))
            phrase_bonus = 0.1 if any(t in doc['text'].lower() for t in list(q_tokens)[:5]) else 0
            score = overlap + phrase_bonus
            if score > 0:
                scored.append((score, doc))
        scored.sort(key=lambda x: x[0], reverse=True)
        return [
            {"id": d['id'], "text": d['text'], "source": d['source'], "url": d['url'], "score": round(score, 3)}
            for score, d in scored[:top_k]
        ]
