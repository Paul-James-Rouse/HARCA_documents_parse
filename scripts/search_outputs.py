#!/usr/bin/env python3
"""Search generated extraction outputs with a simple local BM25-like scorer."""

from __future__ import annotations

import argparse
import json
import math
import re
from collections import Counter
from pathlib import Path
from typing import Any


REPO_ROOT = Path(__file__).resolve().parents[1]
TOKEN_RE = re.compile(r"[a-z0-9]+", flags=re.IGNORECASE)


def tokenize(text: str) -> list[str]:
    return [match.group(0).lower() for match in TOKEN_RE.finditer(text)]


def load_chunks(output_dir: Path) -> list[dict[str, Any]]:
    chunks: list[dict[str, Any]] = []
    for json_path in sorted((output_dir / "json").glob("*.json")):
        doc = json.loads(json_path.read_text(encoding="utf-8"))
        title = doc.get("title_guess") or doc.get("doc_id")
        for chunk in doc.get("chunks", []):
            chunks.append({**chunk, "title_guess": title, "source_pdf": doc.get("source_pdf")})
    return chunks


def score_chunks(query: str, chunks: list[dict[str, Any]]) -> list[tuple[float, dict[str, Any]]]:
    query_terms = tokenize(query)
    if not query_terms:
        return []

    tokenized = [tokenize(chunk.get("text", "") + " " + " ".join(chunk.get("topics", []))) for chunk in chunks]
    doc_freq: Counter[str] = Counter()
    for tokens in tokenized:
        doc_freq.update(set(tokens))

    total_docs = max(1, len(chunks))
    avg_len = sum(len(tokens) for tokens in tokenized) / total_docs
    scored: list[tuple[float, dict[str, Any]]] = []
    for chunk, tokens in zip(chunks, tokenized):
        if not tokens:
            continue
        counts = Counter(tokens)
        score = 0.0
        for term in query_terms:
            if counts[term] == 0:
                continue
            idf = math.log(1 + (total_docs - doc_freq[term] + 0.5) / (doc_freq[term] + 0.5))
            denom = counts[term] + 1.2 * (1 - 0.75 + 0.75 * len(tokens) / max(1, avg_len))
            score += idf * (counts[term] * 2.2 / denom)
        if score > 0:
            scored.append((score, chunk))
    return sorted(scored, key=lambda item: item[0], reverse=True)


def snippet(text: str, length: int = 500) -> str:
    text = re.sub(r"\s+", " ", text).strip()
    return text if len(text) <= length else text[: length - 3].rstrip() + "..."


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("query")
    parser.add_argument("--output-dir", type=Path, default=REPO_ROOT / "outputs")
    parser.add_argument("--limit", type=int, default=10)
    args = parser.parse_args()

    chunks = load_chunks(args.output_dir)
    if not chunks:
        raise SystemExit(f"No chunks found under {args.output_dir / 'json'}")

    results = score_chunks(args.query, chunks)[: args.limit]
    for rank, (score, chunk) in enumerate(results, start=1):
        print(f"{rank}. score={score:.3f} {chunk['title_guess']} p.{chunk['page_start']}")
        print(f"   {chunk['source_pdf']}")
        print(f"   {snippet(chunk.get('text', ''))}")
        print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
