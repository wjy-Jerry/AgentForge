from __future__ import annotations

import argparse
import hashlib
import json
import platform
import re
import sqlite3
import statistics
import tempfile
import time
from collections import Counter
from contextlib import closing
from itertools import chain
from pathlib import Path

from harness.knowledge import CodeKnowledge


BASELINE = "20afc60cd6917e35e672b834bec0a7f8eb09a68d"
RANK = 48
VOCAB_LIMIT = 4096
# Public, hand-judged file-location probes pinned to BASELINE before scoring either retriever.
QUERIES = (
    ("identifier", "workspace_claim", ("harness/persistence.py",)),
    ("identifier", "application_package", ("app/storage/package.py",)),
    ("identifier", "source_path", ("harness/tools.py",)),
    ("identifier", "resolve_model", ("harness/runtime.py",)),
    ("identifier", "CodeKnowledge", ("harness/knowledge.py",)),
    ("identifier", "ScriptedRepairAdapter", ("harness/fixtures.py",)),
    ("identifier", "DockerExecutor", ("harness/sandbox.py",)),
    ("identifier", "ProviderLedger", ("harness/model_gateway.py",)),
    ("behavior", "Which code locks a job folder so two workers cannot run it together?", ("harness/persistence.py",)),
    ("behavior", "Where is download archive assembly and exclusion of implementation byproducts?", ("app/storage/package.py",)),
    ("behavior", "What applies bounded search-and-replace against a revision fingerprint?", ("harness/tools.py",)),
    ("behavior", "Which component enforces external request spending counts and provider token totals?", ("harness/model_gateway.py",)),
    ("behavior", "Where does a graph pause for a person to approve the repaired version?", ("harness/adaptive.py",)),
    ("behavior", "Where are incoming authorization decisions and event-stream responses defined?", ("harness/api.py",)),
    ("behavior", "Where are cycle and missing prerequisites checked before execution?", ("harness/planning.py",)),
    ("behavior", "Which code checks application requirements separately from generated test files?", ("harness/acceptance.py",)),
)


def _terms(text: str) -> list[str]:
    words = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", text)
    return re.findall(r"[^\W_]{2,}", words.lower())


class LatentSemanticSearch:
    """Offline TF-IDF + truncated SVD, projected and cosine-ranked with NumPy."""

    def __init__(self, chunks: list[dict]):
        import numpy as np

        self._np = np
        self.chunks = chunks
        if not chunks:
            raise ValueError("The commit contains no retrievable code chunks")
        terms = [Counter(_terms(f"{row['path']} {row['symbol']} {row['text']}")) for row in chunks]
        document_frequency = Counter(chain.from_iterable(counter.keys() for counter in terms))
        vocabulary = sorted(document_frequency, key=lambda word: (-document_frequency[word], word))[:VOCAB_LIMIT]
        self.vocabulary = {word: index for index, word in enumerate(vocabulary)}
        self.idf = np.array([1 + np.log((len(chunks) + 1) / (document_frequency[word] + 1)) for word in vocabulary])
        matrix = self._normalized(np.stack([self._weighted(counter) for counter in terms]))
        # Working on the document Gram matrix avoids a full dense vocabulary SVD on this small corpus.
        eigenvalues, vectors = np.linalg.eigh(matrix @ matrix.T)
        indices = np.argsort(eigenvalues)[::-1]
        indices = indices[eigenvalues[indices] > 1e-10][:RANK]
        self.projection = (matrix.T @ vectors[:, indices]) / np.sqrt(eigenvalues[indices])
        self.embeddings = self._normalized(matrix @ self.projection)

    def _weighted(self, counts):
        vector = self._np.zeros(len(self.vocabulary))
        for word, count in counts.items():
            index = self.vocabulary.get(word)
            if index is not None:
                vector[index] = (1 + self._np.log(count)) * self.idf[index]
        return vector

    def _normalized(self, matrix):
        norms = self._np.linalg.norm(matrix, axis=-1, keepdims=True)
        return self._np.divide(matrix, norms, out=self._np.zeros_like(matrix), where=norms != 0)

    def search(self, query: str):
        query_embedding = self._normalized(self._weighted(Counter(_terms(query))) @ self.projection)
        similarities = self.embeddings @ query_embedding
        ranks = self._np.argsort(-similarities, kind="stable")
        return (self.chunks[index] for index in ranks if similarities[index] > 1e-8)


def _rank_files(rows, top_k: int) -> list[dict]:
    ranked: dict[str, dict] = {}
    for row in rows:
        path = row["path"]
        if path not in ranked:
            ranked[path] = {field: row[field] for field in ("path", "symbol", "start", "end", "digest")}
        if len(ranked) == top_k:
            break
    return list(ranked.values())


def scores(ranks: list[dict], expected: tuple[str, ...]) -> dict[str, float]:
    hits = [position for position, row in enumerate(ranks, 1) if row["path"] in expected]
    return {"recall_at_k": len(hits) / len(expected), "reciprocal_rank_at_k": 1 / hits[0] if hits else 0.0}


def compare(knowledge: CodeKnowledge, ref: str, *, top_k: int = 5, repeats: int = 7, queries=QUERIES):
    import numpy as np

    started = time.perf_counter_ns()
    commit, file_count = knowledge.index(ref)
    lexical_build_ns = time.perf_counter_ns() - started
    with closing(sqlite3.connect(knowledge.database)) as db:
        db.row_factory = sqlite3.Row
        chunks = [dict(row) for row in db.execute(
            "SELECT path,symbol,start,end,digest,text FROM code WHERE commit_sha=? ORDER BY path,start,symbol", (commit,),
        )]
    known_files = {row["path"] for row in chunks}
    for _, query, expected in queries:
        if not set(expected).issubset(known_files):
            raise ValueError(f"Query judgments for {query!r} include code absent at {commit}")
    started = time.perf_counter_ns()
    semantic = LatentSemanticSearch(chunks)
    semantic_build_ns = time.perf_counter_ns() - started
    methods = {
        "fts5_bm25": lambda query: knowledge.search(commit, query, len(chunks)),
        "numpy_lsa": semantic.search,
    }
    for method in methods.values():
        _rank_files(method(queries[0][1]), top_k)
    measurements = []
    for group, query, expected in queries:
        observed = {name: {"samples_ns": []} for name in methods}
        for repeat in range(repeats):
            order = list(methods) if repeat % 2 == 0 else list(reversed(methods))
            for name in order:
                started = time.perf_counter_ns()
                rank = _rank_files(methods[name](query), top_k)
                observed[name]["samples_ns"].append(time.perf_counter_ns() - started)
                observed[name]["ranks"] = rank
        for result in observed.values():
            result.update(scores(result["ranks"], expected))
        measurements.append({"group": group, "query": query, "relevant_files": expected, "results": observed})
    summaries = {}
    for group in ["all", *dict.fromkeys(row["group"] for row in measurements)]:
        selected = [row for row in measurements if group == "all" or row["group"] == group]
        summaries[group] = {}
        for method in methods:
            observed = [row["results"][method] for row in selected]
            summaries[group][method] = {
                "recall_at_k": statistics.mean(row["recall_at_k"] for row in observed),
                "mrr_at_k": statistics.mean(row["reciprocal_rank_at_k"] for row in observed),
                "median_ms": statistics.median(chain.from_iterable(row["samples_ns"] for row in observed)) / 1e6,
            }
    return {
        "commit": commit, "files": file_count, "chunks": len(chunks), "queries": len(measurements),
        "query_judgments_sha256": hashlib.sha256(json.dumps(queries, ensure_ascii=False).encode()).hexdigest(),
        "k": top_k, "repeats": repeats, "lsa_rank": semantic.projection.shape[1], "lsa_vocabulary": len(semantic.vocabulary),
        "python": platform.python_version(), "numpy": np.__version__, "sqlite": sqlite3.sqlite_version,
        "platform": platform.platform(),
        "build_ms": {"git_snapshot_fts5": lexical_build_ns / 1e6, "lsa_from_indexed_chunks": semantic_build_ns / 1e6},
        "summary": summaries, "measurements": measurements,
    }


def main():
    parser = argparse.ArgumentParser(description="Compare FTS5 and offline latent semantic code search.")
    parser.add_argument("--ref", default=BASELINE)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--top-k", type=int, choices=range(1, 21), default=5)
    parser.add_argument("--repeats", type=int, choices=range(1, 31), default=7)
    args = parser.parse_args()
    # Isolate one commit so corpus frequencies cannot be affected by other indexed revisions.
    with tempfile.TemporaryDirectory() as directory:
        report = compare(CodeKnowledge(Path(directory) / "retrieval.sqlite"), args.ref,
                         top_k=args.top_k, repeats=args.repeats)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps(report["summary"], indent=2))


if __name__ == "__main__":
    main()
