from __future__ import annotations

import hashlib
import math
import re
from pathlib import Path
from typing import Any

from app.config import BASE_DIR, get_settings

TOKEN_RE = re.compile(r"[a-zа-яё0-9]{2,}", re.I)
DIMENSIONS = 384

STOPWORDS = frozenset({
    "и", "в", "во", "не", "что", "он", "на", "я", "с", "со", "как", "а", "то", "все",
    "она", "так", "его", "но", "да", "ты", "к", "у", "же", "вы", "за", "бы", "по",
    "только", "ее", "её", "мне", "было", "вот", "от", "меня", "еще", "ещё", "нет", "о",
    "из", "ему", "теперь", "когда", "даже", "ну", "вдруг", "ли", "если", "уже", "или",
    "ни", "быть", "был", "него", "до", "вас", "нибудь", "опять", "уж", "вам", "ведь",
    "там", "потом", "себя", "ничего", "ей", "может", "они", "тут", "где", "есть", "надо",
    "ней", "для", "мы", "тебя", "их", "чем", "была", "сам", "чтоб", "без", "будто",
    "чего", "раз", "тоже", "себе", "под", "будет", "ж", "тогда", "кто", "этот", "того",
    "потому", "этого", "какой", "совсем", "ним", "здесь", "этом", "один", "почти", "мой",
    "тем", "чтобы", "нее", "неё", "сейчас", "были", "куда", "зачем", "всех", "никогда",
    "можно", "при", "наконец", "два", "об", "другой", "хоть", "после", "над", "больше",
    "тот", "через", "эти", "нас", "про", "всего", "них", "какая", "много", "разве",
    "три", "эту", "моя", "впрочем", "хорошо", "свою", "этой", "перед", "иногда", "лучше",
    "чуть", "том", "нельзя", "такой", "им", "более", "всегда", "конечно", "всю", "между",
    "либо", "также", "иных", "иной", "при", "том", "это", "как", "так", "или", "для",
})

_RU_ENDINGS = (
    "иями", "ями", "ами", "ого", "его", "ому", "ему", "ыми", "ими",
    "ость", "ение", "ание", "ения", "ания", "ием", "ою", "ею",
    "ей", "ой", "ий", "ый", "ая", "яя", "ое", "ее", "ые", "ие",
    "ов", "ев", "ом", "ем", "ам", "ям", "ах", "ях", "ую", "юю",
    "ии", "ию", "ия", "ть", "ся",
    "а", "я", "о", "е", "у", "ю", "ы", "и", "ь",
)

PRODUCT_ALIASES = {
    "auto": "kasko",
    "kasko": "kasko",
    "каско": "kasko",
    "health": "dms",
    "dms": "dms",
    "дмс": "dms",
    "osago": "osago",
    "осаго": "osago",
    "general": "general",
}

_META_LINE_RE = re.compile(
    r"^(?:Продукт|Источник|Страница\s+[^:]+|Положение\s+[^:]+|Закон\s+[^:]+|Образец\s+[^:]+|Проверено(?:\s+[^:]+)?)\s*:",
    re.I,
)


def _stem_ru(token: str) -> str:
    if len(token) < 5 or not ("а" <= token[0] <= "я"):
        return token
    for ending in _RU_ENDINGS:
        if token.endswith(ending) and len(token) - len(ending) >= 4:
            return token[: -len(ending)]
    return token


def _tokens(text: str) -> list[str]:
    result: list[str] = []
    for raw in TOKEN_RE.findall(text):
        token = raw.lower().replace("ё", "е")
        if token in STOPWORDS:
            continue
        result.append(_stem_ru(token))
    return result


def _hash_embedding(text: str) -> list[float]:
    vector = [0.0] * DIMENSIONS
    for token in _tokens(text):
        digest = hashlib.blake2b(token.encode("utf-8"), digest_size=8).digest()
        value = int.from_bytes(digest[:4], "little") % DIMENSIONS
        sign = 1.0 if digest[4] % 2 == 0 else -1.0
        vector[value] += sign
    norm = math.sqrt(sum(v * v for v in vector)) or 1.0
    return [v / norm for v in vector]


def _cosine(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b))


def _split_paragraphs(text: str, max_chars: int) -> list[str]:
    paras = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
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


def _split_markdown(content: str, *, title: str = "", max_chars: int = 850) -> list[tuple[str, str]]:
    """Split markdown into compact, section-labeled (section_title, chunk_text) pairs."""
    lines = content.splitlines()
    sections: list[tuple[str, list[str]]] = []
    current_section = ""
    current_lines: list[str] = []

    for line in lines:
        stripped = line.strip()
        if re.match(r"^#\s+", stripped):
            continue
        if _META_LINE_RE.match(stripped):
            continue
        heading = re.match(r"^##\s+(.+)$", stripped)
        if heading:
            body = "\n".join(current_lines).strip()
            if body:
                sections.append((current_section, [body]))
            current_section = heading.group(1).strip()
            current_lines = []
        else:
            current_lines.append(line)

    tail = "\n".join(current_lines).strip()
    if tail:
        sections.append((current_section, [tail]))

    results: list[tuple[str, str]] = []
    for section_title, parts in sections:
        body = "\n\n".join(parts).strip()
        if not body:
            continue
        header = f"[{title} — {section_title}]" if (title and section_title) else (f"[{title}]" if title else "")
        inner_limit = max(250, max_chars - len(header) - 2) if header else max_chars
        for piece in _split_paragraphs(body, inner_limit):
            chunk = f"{header}\n{piece}".strip() if header else piece
            results.append((section_title or title, chunk))
    return results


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
        self._idf: dict[str, float] = {}
        self._load_files()
        self._compute_idf()
        self._init_chroma()

    def _load_files(self) -> None:
        knowledge_dir = BASE_DIR / "data" / "knowledge"
        for path in sorted(knowledge_dir.glob("*.md")):
            content = path.read_text(encoding="utf-8")
            title_match = re.search(r"^#\s+(.+)$", content, re.M)
            title = title_match.group(1).strip() if title_match else path.stem
            product_match = re.search(r"^Продукт:\s*(\S+)", content, re.M | re.I)
            raw_product = product_match.group(1).strip().lower() if product_match else "general"
            product = PRODUCT_ALIASES.get(raw_product, "general")
            url_match = re.search(r"https?://[^\s)]+", content)
            url = url_match.group(0).rstrip(".,") if url_match else ""
            for index, (section, chunk) in enumerate(_split_markdown(content, title=title)):
                doc_id = hashlib.sha1(f"{path.name}:{index}:{chunk}".encode("utf-8")).hexdigest()
                self.documents.append({
                    "id": doc_id,
                    "text": chunk,
                    "source": title,
                    "section": section,
                    "url": url,
                    "file": path.name,
                    "chunk": index,
                    "product": product,
                    "_tokens": set(_tokens(chunk)),
                    "_embedding": _hash_embedding(chunk),
                })

    def _compute_idf(self) -> None:
        total = len(self.documents)
        if not total:
            self._idf = {}
            return
        df: dict[str, int] = {}
        for doc in self.documents:
            for token in doc["_tokens"]:
                df[token] = df.get(token, 0) + 1
        self._idf = {
            token: math.log((total + 1) / (count + 1)) + 1.0
            for token, count in df.items()
        }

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
            existing = set((self.collection.get(include=[]) or {}).get("ids") or [])
            current = {d["id"] for d in self.documents}
            stale = list(existing - current)
            if stale:
                self.collection.delete(ids=stale)
            if self.documents:
                self.collection.upsert(
                    ids=[d["id"] for d in self.documents],
                    documents=[d["text"] for d in self.documents],
                    metadatas=[
                        {k: d[k] for k in ("source", "section", "url", "file", "chunk", "product")}
                        for d in self.documents
                    ],
                    embeddings=[d["_embedding"] for d in self.documents],
                )
            self.backend = "chromadb"
        except Exception:
            # Keep the app usable when Chroma is not installed or its local store is unavailable.
            self.collection = None
            self.backend = "local"

    @staticmethod
    def format_context(sources: list[dict[str, Any]], max_chars: int = 2200) -> str:
        """Join retrieved snippets within a strict character budget."""
        parts: list[str] = []
        used = 0
        for source in sources:
            text = str(source.get("text") or "").strip()
            if not text:
                continue
            sep = 2 if parts else 0
            if used + sep + len(text) <= max_chars:
                parts.append(text)
                used += sep + len(text)
            elif not parts and max_chars > 80:
                parts.append(text[: max_chars - 1].rstrip() + "…")
                break
            else:
                break
        return "\n\n".join(parts)

    def _apply_budget(self, items: list[dict[str, Any]], top_k: int, max_chars: int) -> list[dict[str, Any]]:
        selected: list[dict[str, Any]] = []
        seen_sections: set[tuple[str, str]] = set()
        used = 0
        for item in items:
            key = (item.get("source", ""), item.get("section", ""))
            if key in seen_sections:
                continue
            text = item.get("text", "")
            sep = 2 if selected else 0
            if selected and used + sep + len(text) > max_chars:
                continue
            seen_sections.add(key)
            if not selected and len(text) > max_chars > 80:
                item = {**item, "text": text[: max_chars - 1].rstrip() + "…"}
            selected.append(item)
            used += sep + len(item["text"])
            if len(selected) >= top_k:
                break
        return selected

    def search(
        self,
        query: str,
        top_k: int = 4,
        *,
        product: str | None = None,
        max_chars: int = 2200,
        min_score: float = 0.08,
    ) -> list[dict[str, Any]]:
        if not query.strip() or not self.documents or top_k <= 0 or max_chars <= 0:
            return []

        target_product = PRODUCT_ALIASES.get((product or "").strip().lower())
        allowed_products = (
            {target_product, "general"}
            if target_product in {"osago", "kasko", "dms"}
            else None
        )
        candidates = (
            [d for d in self.documents if d["product"] in allowed_products]
            if allowed_products
            else self.documents
        )
        if not candidates:
            return []

        q_tokens = _tokens(query)
        q_set = set(q_tokens)
        q_emb = _hash_embedding(query)

        if self.collection is not None:
            try:
                query_kwargs: dict[str, Any] = {
                    "query_embeddings": [q_emb],
                    "n_results": min(max(top_k * 3, 6), len(candidates)),
                    "include": ["documents", "metadatas", "distances"],
                }
                if allowed_products:
                    query_kwargs["where"] = {"product": {"$in": sorted(allowed_products)}}
                result = self.collection.query(**query_kwargs)
                output: list[dict[str, Any]] = []
                ids = result.get("ids", [[]])[0]
                docs = result.get("documents", [[]])[0]
                metas = result.get("metadatas", [[]])[0]
                distances = result.get("distances", [[]])[0]
                for doc_id, doc, meta, distance in zip(ids, docs, metas, distances):
                    doc_product = meta.get("product", "general")
                    base_score = 1.0 - float(distance)
                    if target_product and doc_product == target_product:
                        base_score += 0.05
                    if base_score >= min_score:
                        output.append({
                            "id": doc_id,
                            "text": doc,
                            "source": meta.get("source", "Материал"),
                            "section": meta.get("section", ""),
                            "url": meta.get("url", ""),
                            "product": doc_product,
                            "score": round(base_score, 3),
                        })
                output.sort(key=lambda x: x["score"], reverse=True)
                return self._apply_budget(output, top_k, max_chars)
            except Exception:
                pass

        if not q_set:
            return []
        q_idf_total = sum(self._idf.get(t, 1.0) for t in q_set) or 1.0
        scored: list[tuple[float, dict[str, Any]]] = []
        for doc in candidates:
            overlap_tokens = q_set & doc["_tokens"]
            if not overlap_tokens:
                continue
            lexical = sum(self._idf.get(t, 1.0) for t in overlap_tokens) / q_idf_total
            semantic = max(0.0, _cosine(q_emb, doc["_embedding"]))
            bonus = 0.06 if (target_product and doc["product"] == target_product) else 0.0
            score = lexical * 0.65 + semantic * 0.35 + bonus
            if score >= min_score:
                scored.append((score, doc))
        scored.sort(key=lambda x: x[0], reverse=True)
        ranked = [
            {
                "id": d["id"],
                "text": d["text"],
                "source": d["source"],
                "section": d["section"],
                "url": d["url"],
                "product": d["product"],
                "score": round(score, 3),
            }
            for score, d in scored
        ]
        return self._apply_budget(ranked, top_k, max_chars)
