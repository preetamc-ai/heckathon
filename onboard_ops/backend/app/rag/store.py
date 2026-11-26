"""FAISS-backed policy knowledge base.

Documents in backend/knowledge/*.md are split by markdown section (so every chunk
keeps its document title and section heading for citations), embedded with the
Ollama embedding model and stored in a cosine-similarity FAISS index.

Build or rebuild:  python -m app.rag.store --rebuild
"""
from __future__ import annotations

import argparse
import json
import re
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path

import faiss
import numpy as np
from langchain_text_splitters import RecursiveCharacterTextSplitter

from ..config import get_settings
from ..llm.providers import get_embeddings


@dataclass
class Chunk:
    id: str
    doc_id: str
    title: str
    section: str
    source_file: str
    owner: str
    effective: str
    text: str


def _front_matter(text: str) -> tuple[dict, str]:
    meta: dict[str, str] = {}
    if text.startswith("---"):
        _, fm, body = text.split("---", 2)
        for line in fm.strip().splitlines():
            if ":" in line:
                k, v = line.split(":", 1)
                meta[k.strip()] = v.strip()
        return meta, body
    return meta, text


def load_chunks(knowledge_dir: Path) -> list[Chunk]:
    s = get_settings()
    splitter = RecursiveCharacterTextSplitter(chunk_size=s.rag_chunk_size, chunk_overlap=s.rag_chunk_overlap)
    chunks: list[Chunk] = []
    for path in sorted(knowledge_dir.glob("*.md")):
        meta, body = _front_matter(path.read_text(encoding="utf-8"))
        doc_id = meta.get("doc_id", path.stem)
        title = meta.get("title", path.stem.replace("_", " ").title())
        sections = re.split(r"\n(?=## )", body.strip())
        for sec in sections:
            heading = sec.splitlines()[0].lstrip("# ").strip() if sec.startswith("#") else "Overview"
            body_text = sec.split("\n", 1)[1].strip() if sec.startswith("#") and "\n" in sec else sec
            for i, piece in enumerate(splitter.split_text(body_text)):
                chunks.append(Chunk(id=f"{doc_id}#{len(chunks)}", doc_id=doc_id, title=title, section=heading,
                                    source_file=path.name, owner=meta.get("owner", ""),
                                    effective=meta.get("effective", ""),
                                    text=f"{title} - {heading}\n{piece}" if i == 0 else piece))
    return chunks


def build_index() -> dict:
    s = get_settings()
    chunks = load_chunks(s.knowledge_dir)
    if not chunks:
        raise RuntimeError(f"No markdown documents found in {s.knowledge_dir}")
    vectors = np.array(get_embeddings().embed_documents([c.text for c in chunks]), dtype="float32")
    faiss.normalize_L2(vectors)
    index = faiss.IndexFlatIP(vectors.shape[1])
    index.add(vectors)
    s.faiss_dir.mkdir(parents=True, exist_ok=True)
    faiss.write_index(index, str(s.faiss_dir / "index.faiss"))
    (s.faiss_dir / "chunks.json").write_text(json.dumps([asdict(c) for c in chunks], indent=1), encoding="utf-8")
    meta = {"embed_model": s.ollama_embed_model, "dim": int(vectors.shape[1]), "chunks": len(chunks),
            "documents": len({c.doc_id for c in chunks}), "built_at": datetime.now().isoformat(timespec="seconds")}
    (s.faiss_dir / "meta.json").write_text(json.dumps(meta, indent=1), encoding="utf-8")
    KnowledgeBase.reset()
    return meta


class KnowledgeBase:
    _instance: "KnowledgeBase | None" = None

    def __init__(self) -> None:
        s = get_settings()
        path = s.faiss_dir / "index.faiss"
        if not path.exists():
            raise FileNotFoundError("FAISS index not built. Run: python -m app.rag.store --rebuild")
        self.index = faiss.read_index(str(path))
        self.chunks = [Chunk(**c) for c in json.loads((s.faiss_dir / "chunks.json").read_text(encoding="utf-8"))]
        self.meta = json.loads((s.faiss_dir / "meta.json").read_text(encoding="utf-8"))
        if self.meta.get("embed_model") != s.ollama_embed_model:
            raise RuntimeError(f"Index was built with '{self.meta.get('embed_model')}' but OLLAMA_EMBED_MODEL is "
                               f"'{s.ollama_embed_model}'. Rebuild: python -m app.rag.store --rebuild")

    @classmethod
    def get(cls) -> "KnowledgeBase":
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    @classmethod
    def reset(cls) -> None:
        cls._instance = None

    def search(self, query: str, k: int | None = None, min_score: float | None = None) -> list[dict]:
        s = get_settings()
        k = k or s.rag_top_k
        threshold = s.rag_min_score if min_score is None else min_score
        vec = np.array([get_embeddings().embed_query(query)], dtype="float32")
        faiss.normalize_L2(vec)
        scores, ids = self.index.search(vec, k)
        results = []
        for score, idx in zip(scores[0], ids[0]):
            if idx < 0 or score < threshold:
                continue
            c = self.chunks[idx]
            results.append({"chunk_id": c.id, "doc_id": c.doc_id, "title": c.title, "section": c.section,
                            "source_file": c.source_file, "owner": c.owner, "effective": c.effective,
                            "score": round(float(score), 3), "text": c.text})
        return results

    def status(self) -> dict:
        return {"ready": True, **self.meta}


def kb_status() -> dict:
    try:
        return KnowledgeBase.get().status()
    except Exception as exc:
        return {"ready": False, "error": str(exc)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--rebuild", action="store_true")
    parser.add_argument("--query", help="Run a test query against the index")
    args = parser.parse_args()
    if args.rebuild:
        print(json.dumps(build_index(), indent=1))
    if args.query:
        for r in KnowledgeBase.get().search(args.query, min_score=0):
            print(f"{r['score']:.3f}  {r['title']} > {r['section']}")
