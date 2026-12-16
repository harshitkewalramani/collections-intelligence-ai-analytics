import pytest

from collections_ai import config, rag

# Retrieval from the data quality report needs a package (assignment or synthetic demo) in RELEASE_DIR.
needs_package_docs = pytest.mark.skipif(not (config.RELEASE_DIR / "dq_report" / "Data_Quality_Report.md").exists(),
                                        reason="no dataset package documentation in RELEASE_DIR")

ON_TOPIC = [
    ("What is the difference between gross and attributed recovery?", "METHODOLOGY"),
    ("Why is a randomized pilot needed before a large rollout?", "METHODOLOGY"),
    ("Why are borrower IDs unreliable?", "AUDIT_FINDINGS"),
    pytest.param("How were duplicate payments handled?", "Data_Quality_Report", marks=needs_package_docs),
]
OFF_TOPIC = ["What is the capital of France?", "How do I bake a chocolate cake?",
             "What is the company's employee leave policy?", "What is our marketing budget for TV ads?"]


@pytest.fixture(scope="module")
def kb():
    return rag.KnowledgeBase()


@pytest.mark.parametrize("query,expected_source", ON_TOPIC)
def test_relevant_source_is_retrieved_with_citation(kb, query, expected_source):
    passages = kb.search(query)
    assert any(expected_source in p.source for p in passages)
    assert all(p.section and p.citation for p in passages)


@pytest.mark.parametrize("query", OFF_TOPIC)
def test_off_topic_is_insufficient_evidence(kb, query):
    assert kb.search(query) == []


def test_only_documentation_is_indexed(kb):
    assert not any(d.metadata["source"].endswith(".csv") for d in kb.chunks)


def test_project_readme_is_not_indexed(kb):
    # The README is a public overview with illustrative figures, not an approved citation source.
    assert not any(d.metadata["source"] == "README.md" for d in kb.chunks)


def test_external_corpus_is_curated_before_search():
    current = rag.KnowledgeBase(current_only=True)
    assert all(d.metadata["source"].startswith(("metrics.yaml:", "docs/METHODOLOGY.md", "docs/AUDIT_FINDINGS.md")) for d in current.chunks)
    assert current.search("What is the difference between gross and attributed recovery?")
    exact = current.search("METHODOLOGY.md")
    assert exact and all(p.retrieval_method == "source_lookup" and p.similarity is None for p in exact)
