"""Retrieval over project documentation: LangChain splitters, local ONNX embeddings, FAISS.

Retrieved text is context to quote and cite. It is never executed and never the source of numbers.
"""
from __future__ import annotations

import json
import logging
import zipfile
from dataclasses import dataclass
from pathlib import Path
from xml.etree import ElementTree

from langchain_community.vectorstores import FAISS
from langchain_core.documents import Document
from langchain_core.embeddings import Embeddings
from langchain_text_splitters import MarkdownHeaderTextSplitter, RecursiveCharacterTextSplitter

from . import config, semantic

log = logging.getLogger(__name__)

EMBEDDING_MODEL = "BAAI/bge-small-en-v1.5"
MIN_SIMILARITY = 0.62  # cosine; calibrated against on-topic and off-topic queries in test_rag.py
_WORD = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


class LocalEmbeddings(Embeddings):
    def __init__(self, model: str = EMBEDDING_MODEL) -> None:
        from fastembed import TextEmbedding

        self._model = TextEmbedding(model, cache_dir=str(config.CACHE_DIR / "fastembed"))

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [v.tolist() for v in self._model.embed(texts)]

    def embed_query(self, text: str) -> list[float]:
        return next(iter(self._model.query_embed(text))).tolist()


@dataclass(frozen=True)
class Passage:
    text: str
    source: str
    section: str
    similarity: float | None
    retrieval_method: str = "semantic"

    @property
    def citation(self) -> str:
        return f"{self.source} § {self.section}"


def _docx_text(path: Path) -> str:
    with zipfile.ZipFile(path) as zf:
        root = ElementTree.fromstring(zf.read("word/document.xml"))
    paragraphs = ("".join(t.text or "" for t in p.iter(f"{_WORD}t")) for p in root.iter(f"{_WORD}p"))
    return "\n\n".join(p for p in paragraphs if p.strip())


def _notebook_markdown(path: Path) -> str:
    cells = json.loads(path.read_text(encoding="utf-8"))["cells"]
    return "\n\n".join("".join(c["source"]) for c in cells if c["cell_type"] == "markdown")


def load_documents() -> list[Document]:
    """Project documentation only. Data files are never indexed."""
    release = config.RELEASE_DIR
    sources: list[tuple[str, Path]] = [
        ("docs/AUDIT_FINDINGS.md", config.DOCS_DIR / "AUDIT_FINDINGS.md"),
        ("docs/METHODOLOGY.md", config.DOCS_DIR / "METHODOLOGY.md"),
        # The root README is a public project overview with illustrative figures, not governed methodology,
        # and is not an approved citation source in eval/run_eval.py, so it is deliberately not indexed.
        ("release/dq_report/Data_Quality_Report.md", release / "dq_report" / "Data_Quality_Report.md"),
        ("release/docs/FINAL_README.md", release / "docs" / "FINAL_README.md"),
        ("release/golden_docs/README.md", release / "golden_docs" / "README.md"),
    ]
    documents: list[Document] = []
    for name, path in sources:
        if not path.exists():
            log.warning("document missing, skipped: %s", name)
            continue
        if path.suffix == ".docx":
            text = _docx_text(path)
        elif path.suffix == ".ipynb":
            text = _notebook_markdown(path)
        else:
            text = path.read_text(encoding="utf-8", errors="replace")
        current = name.startswith(("docs/AUDIT_FINDINGS", "docs/METHODOLOGY"))
        if not current:
            text = "Historical source. Verify numerical claims using current governed calculations.\n\n" + text
        documents.append(Document(page_content=text, metadata={"source": name, "evidence_status": "current" if current else "historical"}))
    for metric_id, m in semantic.registry().metrics.items():
        body = (f"# Metric: {m['name']}\n\n{m['description']}\nDefinition: {m['technical_definition']}\n"
                f"Formula: {m['formula']}\nAttribution: {m['attribution']}\nIncludes: {m['includes']}\n"
                f"Excludes: {m['excludes']}\nLimitations: {m['limitations']}")
        documents.append(Document(page_content=body, metadata={"source": f"metrics.yaml:{metric_id}"}))
    return documents


def chunk(documents: list[Document]) -> list[Document]:
    by_header = MarkdownHeaderTextSplitter([("#", "h1"), ("##", "h2"), ("###", "h3")], strip_headers=False)
    by_size = RecursiveCharacterTextSplitter(chunk_size=800, chunk_overlap=100)
    chunks: list[Document] = []
    for doc in documents:
        for part in by_header.split_text(doc.page_content):
            headers = part.metadata
            section = headers.get("h3") or headers.get("h2") or headers.get("h1") or "body"
            for text in by_size.split_text(part.page_content):
                if len(text.strip()) < 40:
                    continue
                chunks.append(Document(page_content=text,
                                       metadata={**doc.metadata, "section": section, "chunk_id": len(chunks)}))
    return chunks


class KnowledgeBase:
    def __init__(self, embeddings: Embeddings | None = None, current_only: bool = False) -> None:
        documents = load_documents()
        if current_only:
            documents = [doc for doc in documents if doc.metadata["source"].startswith(("metrics.yaml:", "docs/METHODOLOGY.md", "docs/AUDIT_FINDINGS.md"))]
        self.chunks = chunk(documents)
        self.store = FAISS.from_documents(self.chunks, embeddings or LocalEmbeddings())

    def search(self, query: str, k: int = 4, min_similarity: float = MIN_SIMILARITY) -> list[Passage]:
        """Top-k passages above the threshold. An empty list means insufficient evidence."""
        exact = [doc for doc in self.chunks if query.strip().casefold() in
                 {doc.metadata["source"].casefold(), doc.metadata["source"].rsplit("/", 1)[-1].casefold()}]
        if exact:
            return [Passage(doc.page_content, doc.metadata["source"], doc.metadata["section"], None, "source_lookup") for doc in exact[:k]]
        hits = self.store.similarity_search_with_score(query, k=k)
        passages = [
            # bge vectors are unit length, so cosine = 1 - squared_L2 / 2
            Passage(d.page_content, d.metadata["source"], d.metadata["section"], 1 - float(score) / 2)
            for d, score in hits
        ]
        return [p for p in passages if p.similarity >= min_similarity]
