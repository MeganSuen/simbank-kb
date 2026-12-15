"""Group a local Chinese/English keyword search by knowledge entity type."""
import argparse
from collections import defaultdict
import json
import math
from pathlib import Path
import re


def terms(value):
    words = set()
    for token in re.findall(r"[a-z0-9_-]+|[\u3400-\u9fff]+", value.casefold()):
        if re.fullmatch(r"[a-z0-9_-]+", token):
            words.add(token)
        elif len(token) == 1:
            words.add(token)
        else:
            words.update(token[i:i+2] for i in range(len(token)-1))
    return words


def search(chunks, query, limit=10):
    qterms = terms(query)
    frequencies = defaultdict(int)
    entries = []
    for r in chunks:
        title, body = terms(r["title"]), terms(r["text"])
        for key in qterms & (title | body):
            frequencies[key] += 1
        entries.append((r, title, body))
    weighted = {key: math.log1p(len(entries) / max(freq, 1)) for key, freq in frequencies.items()}
    found = defaultdict(list)
    for r, title, body in entries:
        score = sum(weighted[key] * 4 for key in qterms & title)
        score += sum(weighted[key] for key in qterms & body) / (1 + len(body) / 140)
        score += 6 if query.casefold() in r["title"].casefold() else 0
        if score > 0:
            found[r["entity_type"]].append({
                "id": r["entity_id"], "chunk_id": r["id"], "title": r["title"], "score": round(score, 4),
                "refs": r["refs"], "source_ids": r["source_ids"],
            })
    return {kind: sorted(group, key=lambda hit: (-hit["score"], hit["id"]))[:limit] for kind, group in found.items()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("query")
    parser.add_argument("--limit", type=int, default=10)
    args = parser.parse_args()
    pack = Path(__file__).resolve().parents[1]
    chunks = json.loads((pack / "retrieval/chunks.json").read_text())
    print(json.dumps(search(chunks, args.query, args.limit), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
