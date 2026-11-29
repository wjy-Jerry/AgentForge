import pytest

from harness.knowledge import CodeKnowledge
from harness.retrieval_eval import BASELINE, LatentSemanticSearch, _rank_files, compare, scores


def _chunk(path, content, start):
    return {"path": path, "text": content, "symbol": "", "start": start, "end": start + 1, "digest": "d"}


def test_semantic_search_deduplicates_files_and_handles_unknown_query():
    pytest.importorskip("numpy")
    ranker = LatentSemanticSearch([
        _chunk("patch.py", "change patch edit repair", 1),
        _chunk("patch.py", "patch replace edit", 3),
        _chunk("billing.py", "pay invoice billing", 1),
    ])
    ranking = _rank_files(ranker.search("edit patch"), 2)
    assert [item["path"] for item in ranking] == ["patch.py"]
    assert _rank_files(ranker.search("unseen"), 2) == []


def test_path_recall_and_reciprocal_rank_are_independent():
    ranking = [{"path": "other"}, {"path": "a"}, {"path": "b"}]
    assert scores(ranking, ("a", "b", "c")) == {"recall_at_k": 2 / 3, "reciprocal_rank_at_k": 0.5}


def test_fixed_commit_retrieval_smoke(tmp_path):
    pytest.importorskip("numpy")
    report = compare(CodeKnowledge(tmp_path / "index.sqlite"), BASELINE, repeats=1,
                     queries=(("identifier", "application_package", ("app/storage/package.py",)),))
    assert report["commit"] == BASELINE
    assert report["files"] > 20 and report["chunks"] > report["files"]
    assert report["summary"]["all"]["fts5_bm25"]["recall_at_k"] == 1.0
    results = report["measurements"][0]["results"]
    assert results["numpy_lsa"]["ranks"] and results["numpy_lsa"]["samples_ns"][0] > 0
