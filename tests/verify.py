"""Check hashes, confidentiality markers, Schema, references and offline behavior."""
from collections import Counter, defaultdict
import hashlib
import importlib.util
import json
from pathlib import Path
import re
import sys
from urllib.parse import unquote, urlsplit

from match import legacy_projection, match, opportunity_units

PACK = Path(__file__).resolve().parents[1]


def load(path):
    return json.loads((PACK / path).read_text(encoding="utf-8"))


def anchors(text):
    names = set()
    for line in re.findall(r"(?m)^#{1,6} (.+)$", text):
        label = re.sub(r"[^\w\- ]", "", line.lower()).replace(" ", "-")
        names.add(label)
    return names


def verify_files(manifest):
    files = {r["path"]: r for r in manifest["files"]}
    assert len(files) == len(manifest["files"])
    actual = {
        p.relative_to(PACK).as_posix()
        for p in PACK.rglob("*")
        if p.is_file() and p != PACK / "manifest.json" and p.relative_to(PACK).parts[0] != ".git"
    }
    assert actual == set(files), (actual - set(files), set(files) - actual)
    md = {}
    for path, row in files.items():
        p = PACK / path
        raw = p.read_bytes()
        assert p.resolve().is_relative_to(PACK) and not p.is_symlink()
        assert len(raw) == row["bytes"] and hashlib.sha256(raw).hexdigest() == row["sha256"], path
        if p.suffix != ".py":
            body = raw.decode("utf-8")
            assert not re.search(r"(?i)(/Users/|/(?:Volumes|private/var)/|(?:RAW_MATERIAL|_CONTROL|_WORK)/|\bIN-\d{3}\b|\b1[3-9]\d{9}\b|base64,)", body), path
            if p.suffix == ".md":
                md[p] = body
    mda = {p: anchors(body) for p, body in md.items()}
    link_count = 0
    for p, body in md.items():
        for link in re.findall(r"\]\(([^\s)]+)\)", body):
            parts = urlsplit(link)
            if parts.scheme in {"http", "https"}:
                continue
            assert not parts.scheme and not parts.netloc, (p, link)
            dest = (p.parent / unquote(parts.path)).resolve() if parts.path else p
            assert dest.is_relative_to(PACK) and dest.exists(), (p, link)
            if parts.fragment:
                assert unquote(parts.fragment) in mda.get(dest, set()), (p, link)
            link_count += 1
    return len(files), link_count


def verify_knowledge(k):
    groups = {key: rows for key, rows in k.items() if isinstance(rows, list) and key != "categories"}
    entities = {r["id"]: r for rows in groups.values() for r in rows}
    assert len(entities) == sum(map(len, groups.values()))
    for row in entities.values():
        for field in ("source_ids", "product_ids", "service_ids", "alternatives", "handoff", "parent_ids"):
            assert set(row.get(field, [])) <= entities.keys(), (row["id"], field, set(row.get(field, [])) - entities.keys())
    candidates = defaultdict(set)
    registry = load("data/conditions.json")["keys"]
    by_condition = defaultdict(set)
    all_bindings = {}
    for r in k["rules"]:
        assert r["candidate"] in {p["id"] for n in ("products", "services") for p in k[n]}, r
        candidates[r["candidate"]].add(r["id"])
        required = set(r["required"]) | {key for clause in r["required_if"] for key in clause["required"]}
        used = required | set(r["blocks_when_true"]) | {clause["when"] for clause in r["required_if"]}
        assert len(r["required"]) == len(set(r["required"])) and r["signals"]
        for key in used:
            by_condition[key].add(r["id"])
        all_bindings[r["id"]] = required
    assert {key: set(rid for role, ids in r["roles"].items() if role != "support" for rid in ids)
            for key, r in registry.items() if set(r["roles"]) - {"support"}} == dict(by_condition)
    assert set(candidates) == {r["id"] for n in ("products", "services") for r in k[n]}
    audited = {r["candidate"]: r for r in load("data/gate-audit.json")}
    assert set(audited) == set(candidates)
    by_rule = {r["id"]: r for r in k["rules"]}
    assert Counter(len(v) for v in candidates.values()) == {1: 66, 2: 40, 3: 1}
    for rid, ids in candidates.items():
        p = entities[rid]
        gate = p["gate_policy"]
        assert gate == audited[rid]["gate"] and set(gate["path_requirements"]) == ids
        for rule_id, keys in gate["path_requirements"].items():
            r = by_rule[rule_id]
            assert all_bindings[rule_id] == set(gate["common"] + keys) | {
                k for c in r["required_if"] for k in c["required"]}
            assert not set(keys) & set(gate["common"])
            assert all(c in r["required_if"] for c in gate["required_if"])
            assert set(gate["block_when_true"]) <= set(r["blocks_when_true"])
        assert all(x["target"] in entities and rid != x["target"] for x in p.get("offer_relations", []))
    for label, rows in load("data/signals.json")["signals"].items():
        for row in rows:
            rule = by_rule[row["rule_id"]]
            assert row["candidate"] == rule["candidate"] and label in rule["signals"]
            assert row["evidence_keys"] == rule["required"]
    task_rows = load("data/build-tasks.json")
    assert len(task_rows) == len({task["id"] for task in task_rows}) == 88
    tasks = {row["id"]: row for row in task_rows}
    for p in k["products"]:
        assert p["mechanism"] and p["operating_design"]["cash_and_capacity"] and p["negative_example"] and p["source_ids"], p["id"]
        assert set(p["task_ids"]) <= tasks.keys()
        seen = defaultdict(set)
        for c in p["conditions"]:
            if c["mode"] == "executable":
                assert c["test"] == registry[c["key"]]["definition"]
                for rid in c["rule_ids"]:
                    assert rid in candidates[p["id"]] and c["key"] in all_bindings[rid], (rid, p["id"])
                    seen[rid].add(c["key"])
            else:
                assert not c["rule_ids"]
        assert all(seen[rid] == all_bindings[rid] for rid in candidates[p["id"]]), p["id"]
    for t in task_rows:
        refs = {t["primary_id"], *t["secondary_ids"]}
        assert refs <= entities.keys() and all(t["id"] in entities[r]["task_ids"] for r in refs), t
    compatibility = load("integration/v1.0-to-v1.1.json")
    assert len(compatibility) == len({r["old_id"] for r in compatibility}) == 44
    for row in compatibility:
        assert row["old_id"] == row["new_id"] and row["old_status"] == row["new_status"] == entities[row["new_id"]]["status"]
    assert len(list((PACK / "handbook").glob("*.md"))) == 15
    assert set(load("data/operating-cases.json")) == {r["id"] for r in k["cases"]}
    return groups, entities, registry, candidates


def verify_retrieval(entities):
    ix = load("retrieval/index.json")
    chunks = load("retrieval/chunks.json")
    by_chunk = {row["id"]: row for row in chunks}
    assert len(by_chunk) == len(chunks)
    assert set(ix["entity_to_chunk"]) == set(entities) | {r["entity_id"] for r in chunks if r["entity_type"] == "module"}
    reverse = defaultdict(set)
    for r in chunks:
        assert ix["entity_to_chunk"][r["entity_id"]] == r["id"], r["id"]
        for ref in r["refs"]:
            assert ref in entities, (r["id"], ref)
            reverse[ref].add(r["entity_id"])
    assert {key: set(values) for key, values in ix["incoming"].items()} == dict(reverse)
    for d in ix["facets"].values():
        for keys in d.values():
            assert set(keys) <= by_chunk.keys()
    spec = importlib.util.spec_from_file_location("local_search", PACK / "retrieval/search.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    results = []
    for row in load("tests/retrieval-fixtures.json"):
        groups = module.search(chunks, row["query"])
        found = {}
        for group, req in row["expected"].items():
            ranked = [r["id"] for r in groups.get(group, [])]
            assert set(req) <= set(ranked), (row["query"], group, req, ranked)
            found[group] = {rid: ranked.index(rid) + 1 for rid in req}
        results.append({"query": row["query"], "expected_ranks": found, "pass": True})
    return len(chunks), results


def verify_rows(k, payload, observed):
    keys = [row["candidate"] for row in observed]
    assert len(keys) == len(set(keys))
    expected = match({**k, "rules": list(reversed(k["rules"]))}, payload)
    assert expected == observed, "rule order changed a candidate conclusion or its reasons"
    assert [r["candidate"] for r in legacy_projection(observed)] == keys
    for row in observed:
        paths = row["path_diagnostics"]
        chosen = row["status"]
        assert row["triggered_rule_ids"] == [p["rule_id"] for p in paths]
        assert row["applicable_rule_ids"] == [p["rule_id"] for p in paths if p["status"] != "excluded"]
        assert len(row["triggered_rule_ids"]) == len(set(row["triggered_rule_ids"]))
        assert row["scope"] == payload.get("scope")
        assert row["rule_id"] in row["triggered_rule_ids"]
        common = row["common_evidence"]
        if chosen == "priority":
            assert any(p["status"] == "priority" for p in paths)
            assert not (common["pending_evidence"] or common["failed_evidence"] or common["blockers"])
        elif chosen == "excluded":
            assert all(p["status"] == "excluded" for p in paths)
        assert not row["recommendation_position"]["incremental_capacity_established"]


def run():
    from jsonschema import Draft202012Validator, FormatChecker

    manifest = load("manifest.json")
    files, links = verify_files(manifest)
    k = load("data/knowledge.json")
    assert (k["knowledge_version"], k["schema_version"]) == (manifest["knowledge_version"], manifest["schema_version"])
    groups, entities, registry, candidates = verify_knowledge(k)
    chunks, retrieval = verify_retrieval(entities)
    validators = {}
    for name in ("knowledge", "match-input", "match-output"):
        schema = load(f"schemas/{name}.schema.json")
        Draft202012Validator.check_schema(schema)
        validators[name] = Draft202012Validator(schema, format_checker=FormatChecker())
    validators["knowledge"].validate(k)

    change_file = "tests/historical-expectation-changes.json"
    approved = {(r["fixture_set"], r["id"], r["candidate"]): r for r in load(change_file)}
    applied, results, masks = set(), {}, Counter()
    for name in ("fixtures-v1.0", "fixtures", "fixtures-v1.1.1"):
        scenario_rows = load(f"tests/{name}.json")
        entries = []
        assertion_count = 0
        for case in scenario_rows:
            payload = case["input"]
            validators["match-input"].validate(payload)
            observed = match(k, payload)
            validators["match-output"].validate(observed)
            verify_rows(k, payload, observed)
            by_id = {row["candidate"]: row for row in observed}
            assertions = 0
            for expected in case["expect"]:
                rid = expected["candidate"]
                key = (name, case["id"], rid)
                row = by_id.get(rid, {})
                target = expected["state"]
                if key in approved:
                    item = approved[key]
                    assert item["before"] == target and item["why"]
                    target = item["after"]
                    applied.add(key)
                assert row.get("status", "absent") == target, (name, case["id"], rid, target, row.get("status"))
                if "paths" in expected:
                    assert row.get("triggered_rule_ids") == expected["paths"], (case["id"], rid, row.get("triggered_rule_ids"))
                if "evidence" in expected:
                    assert all(row["evidence_status"][key] == value for key, value in expected["evidence"].items()), case["id"]
                if "path_state" in expected:
                    assert {p["rule_id"]:p["status"] for p in row["path_diagnostics"]} == expected["path_state"], case["id"]
                assertions += 1
            if not case["expect"]:
                assert not observed, case["id"]
                assertions += 1
            # States with the same cash-debt scope share one group, even across
            # variants, while independent services retain their own positions.
            assert len({r["recommendation_position"]["key"] for r in observed
                        if r["recommendation_position"]["lane"] == "cash_debt_candidates"}) <= 1
            units = opportunity_units(observed)
            assert sum(u["net_gap_count"] for u in units) <= 1
            if "one-gap" in case["id"]:
                assert sum(u["net_gap_count"] for u in units) == 1
            for r in observed:
                masks[len(r["triggered_rule_ids"])] += 1
            entries.append({"id":case["id"],"output":observed,"opportunity_units":units})
            assertion_count += assertions
        results[name] = {"scenarios":len(scenario_rows), "assertions":assertion_count, "details":entries}
    assert applied == set(approved)
    assert (results["fixtures-v1.0"]["scenarios"], results["fixtures-v1.0"]["assertions"]) == (43, 71)
    assert (results["fixtures"]["scenarios"], results["fixtures"]["assertions"]) == (301, 336)
    print(json.dumps({"status":"pass", "schema":"Draft 2020-12 + FormatChecker", "tracked_files":files,
        "links":links, "groups":{key:len(rows) for key,rows in groups.items()}, "condition_keys":len(registry),
        "routable":len(candidates), "matched_entrance_counts":dict(masks), "chunks":chunks, "retrieval":retrieval,
        "historical_expectation_adjustments":len(approved), "regression":results}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    run()
