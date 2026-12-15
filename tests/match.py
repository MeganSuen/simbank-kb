"""Resolve one operating conclusion per candidate and retain entrance diagnostics."""
import argparse
from datetime import date
import json
from pathlib import Path

FLAGS = {"verified", "asserted", "conflict", "unknown"}
SCOPE_KEYS = {"subject", "project", "transaction", "purpose"}
DEBT = {"loan", "lease_debt", "capital_advice"}
PREFERENCES = {"not_requested", "unconfirmed", "confirmed", "debt_declined", "services_only"}
RANK = {"priority": 0, "verify": 1, "research_only": 2, "excluded": 3}


def observations(items, scope, as_of):
    result = {}
    for key, item in items.items():
        if item.get("state") not in FLAGS or type(item.get("value")) not in {bool, type(None)}:
            raise ValueError(f"Invalid observation: {key}")
        if item["state"] == "verified" and (
            type(item.get("value")) is not bool or not isinstance(item.get("ref"), str) or not item["ref"].strip()
        ):
            raise ValueError(f"Verified observation needs a Boolean value and reference: {key}")
        reason = None
        observed_at = date.fromisoformat(item["observed_at"]) if "observed_at" in item else None
        valid_through = date.fromisoformat(item["valid_through"]) if "valid_through" in item else None
        if item.get("scope") != scope:
            reason = "missing_or_mismatched_scope"
        elif scope is not None and observed_at is None:
            reason = "missing_observation_date"
        elif observed_at and valid_through and valid_through < observed_at:
            raise ValueError(f"Invalid observation interval: {key}")
        elif as_of and observed_at and observed_at > as_of:
            reason = "future_observation"
        elif as_of and valid_through and valid_through < as_of:
            reason = "expired_observation"
        result[key] = (item, reason)
    return result


def verified(mapping, key):
    item, reason = mapping.get(key, ({}, None))
    return item.get("value") if reason is None and item.get("state") == "verified" else None


def canonicalize(mapping, aliases):
    result = dict(mapping)
    for alias, canonical in aliases.items():
        if alias not in result:
            continue
        item, reason = result.pop(alias)
        prior, prior_reason = result.get(canonical, ({}, "missing"))
        if prior_reason is not None and reason is None or not prior:
            result[canonical] = (item, reason)
        elif reason is None and (
            item["state"] == "conflict" or prior["state"] == "conflict" or
            item["state"] == prior["state"] == "verified" and item["value"] != prior["value"]
        ):
            result[canonical] = ({"state": "conflict", "value": None}, None)
        elif reason is None and item["state"] == "verified" and prior["state"] != "verified":
            result[canonical] = (item, reason)
    return result


def assessment(mapping, key):
    item, reason = mapping.get(key, ({}, None))
    if reason is not None:
        return reason
    if item.get("state") == "verified":
        return "verified_true" if item["value"] else "verified_false"
    return item.get("state", "missing")


def preference(payload, evidence, scope):
    value = payload.get("financing_preference")
    prior = verified(evidence, "financing_wanted")
    if value is not None and value not in PREFERENCES:
        raise ValueError("Unknown financing preference")
    if value == "confirmed" and prior is False:
        raise ValueError("Conflicting financing preferences")
    if prior is False:
        return "debt_declined" if value != "services_only" else value
    return value or ("confirmed" if prior is True else "not_requested" if scope is not None else "legacy_unspecified")


def rejects(instrument, intent):
    return (
        intent in {"debt_declined", "services_only"} and instrument in DEBT
        or intent == "services_only" and instrument == "credit_commitment"
    )


def diagnosed(evidence, required, blocks, clauses):
    keys = list(dict.fromkeys(required))
    pending_trigger = []
    known_trigger = []
    for clause in clauses:
        key = clause["when"]
        when = verified(evidence, key)
        if when is True:
            keys.extend(x for x in clause["required"] if x not in keys)
        if when is None:
            pending_trigger.append(key)
        else:
            known_trigger.append(key)
    failed = [k for k in keys if verified(evidence, k) is False]
    confirmed = [k for k in keys if verified(evidence, k) is True]
    waiting = [k for k in keys if verified(evidence, k) is None] + pending_trigger
    triggered = [k for k in blocks if verified(evidence, k) is True]
    # A current contradictory claim of gap resolution needs explicit reconciliation.
    waiting += [k for k in blocks if assessment(evidence, k) == "conflict"]
    statuses = {k: assessment(evidence, k) for k in dict.fromkeys(keys + blocks + pending_trigger + known_trigger)}
    return {
        "verified_evidence": confirmed, "failed_evidence": failed, "pending_evidence": waiting,
        "evidence_status": statuses, "blockers": triggered,
        "conflicts": [k for k in waiting if statuses[k] == "conflict"],
        "ignored_evidence": {k: s for k, s in statuses.items() if s.endswith("_observation") or s.endswith("_scope") or s.endswith("_date")},
    }


def union(*values):
    return list(dict.fromkeys(x for group in values for x in group))


def material_path(path, signals, evidence, common, entity, intent, scope, payload, categories):
    seen = [
        k for k in path["signals"] if k in signals and signals[k][1] is None
        and (verified(signals, k) is True or (
            signals[k][0]["state"] in {"asserted", "conflict"} and signals[k][0]["value"] is not False
        ))
    ]
    if not seen:
        return None
    policy = entity["gate_policy"]
    checks = diagnosed(evidence, policy["path_requirements"][path["id"]],
                       [k for k in path["blocks_when_true"] if k not in policy["block_when_true"]],
                       [c for c in path["required_if"] if c not in policy["required_if"]])
    scope_pending = path["scoped_only"] and scope is None
    stage_pending = payload.get("stage") not in entity.get("stageTags", categories)
    hypothesis = not any(verified(signals, key) is True for key in seen)
    intent_pending = entity["mechanism_type"] in DEBT and intent in {"not_requested", "unconfirmed"}
    intent_denied = rejects(entity["mechanism_type"], intent)
    hard = bool(common["failed_evidence"] or common["blockers"] or intent_denied)
    path_rejected = bool(checks["failed_evidence"] or checks["blockers"])
    path_pending = bool(checks["pending_evidence"] or hypothesis or scope_pending or stage_pending)
    local_state = "excluded" if path_rejected else "verify" if path_pending else "priority"
    if path_rejected or hard:
        state = "excluded"
    elif entity.get("status") == "research_only":
        state = "research_only"
    elif common["pending_evidence"] or path_pending or intent_pending:
        state = "verify"
    else:
        state = "priority"
    return {
        "rule_id": path["id"], "order": path["order"], "status": state,
        "local_path_state": local_state, "signals": seen, "signal_hypothesis": hypothesis,
        "signal_evidence_status": {s: assessment(signals, s) for s in seen},
        "scope_to_verify": scope_pending, "stage_to_verify": stage_pending, "intent_to_verify": intent_pending,
        "common_gate_rejected": hard, "path_evidence": checks, "need": path["need"], "first_question": path["first_question"],
        "next_action": path["next_action"], "source_ids": path["source_ids"], "basis": path["basis"],
        "alternatives": path["alternatives"], "handoff": path["handoff"],
    }


def position(entity, scope):
    mechanism = entity["mechanism_type"]
    lane = (
        "cash_debt_candidates" if mechanism in DEBT else
        "credit_commitment" if mechanism == "credit_commitment" else
        "independent_service_or_transfer"
    )
    return {
        "context": scope, "lane": lane,
        "key": lane if lane != "independent_service_or_transfer" else entity["id"],
        "incremental_capacity_established": False,
        "basis": ("同一用途的净资金缺口只评估一次，各工具以备选或已有证据界定的组合份额列示。"
                  if lane == "cash_debt_candidates" else
                  "信用责任、保险保障及综合服务各按实际承担的义务核实，与现金债务分列。"),
        "relations": entity.get("offer_relations", []),
    }


def make_conclusion(entity, options, common, intent, entities, scope):
    options.sort(key=lambda p: (p["order"], p["rule_id"]))
    surviving = [p for p in options if p["status"] != "excluded"]
    complete = [p for p in surviving if p["status"] == "priority"]
    # Different paths cannot waive a global gate. Once the gate passes, a
    # verified applicable path suffices, and failed branches remain visible.
    governing = (complete or surviving or options)[0]
    state = "priority" if complete else "excluded" if not surviving else (
        "research_only" if entity.get("status") == "research_only" else "verify")
    detail = governing["path_evidence"]
    predicate = lambda rid: not rejects(entities[rid]["mechanism_type"], intent)
    payload = {key: governing[key] for key in (
        "rule_id", "order", "need", "first_question", "signal_hypothesis",
        "scope_to_verify", "stage_to_verify", "intent_to_verify",
    )}
    payload.update({
        "candidate": entity["id"], "name": entity["name"], "status": state, "scope": scope,
        "triggered_rule_ids": [p["rule_id"] for p in options], "applicable_rule_ids": [p["rule_id"] for p in surviving],
        "resolution": "common_or_all_paths_failed" if not surviving else "common_and_path_verified" if complete else "study_or_verify",
        "signals": union(*(p["signals"] for p in options)), "path_diagnostics": options, "common_evidence": common,
        "evidence_status": {**detail["evidence_status"], **common["evidence_status"]},
        "verified_evidence": union(common["verified_evidence"], detail["verified_evidence"]),
        "failed_evidence": union(common["failed_evidence"], detail["failed_evidence"]),
        "pending_evidence": union(common["pending_evidence"], detail["pending_evidence"]),
        "ignored_evidence": {**detail["ignored_evidence"], **common["ignored_evidence"]},
        "blockers": union(common["blockers"], detail["blockers"]),
        "conflicts": union(common["conflicts"], detail["conflicts"]),
        "no_financing_requested": rejects(entity["mechanism_type"], intent), "financing_preference": intent,
        "next_action": (
            "记录已核排除依据与本次用途。尊重客户意愿，确认是否需要独立服务。" if state == "excluded"
            else "先确认是否存在资金缺口、客户意愿和仍待核的证据。" + governing["next_action"]
            if governing["intent_to_verify"] else governing["next_action"]
        ),
        "alternatives_to_verify": [x for x in governing["alternatives"] if predicate(x)],
        "handoff": [x for x in governing["handoff"] if predicate(x)],
        "source_ids": union(*(p["source_ids"] for p in options)),
        "channel": "partner_consultation" if entity.get("status") == "partner_reference" else "operating_conversation",
        "recommendation_position": position(entity, scope),
    })
    return payload


def match(knowledge, payload):
    scope = payload.get("scope")
    if scope is not None and (
        not isinstance(scope, dict) or set(scope) != SCOPE_KEYS
        or not all(isinstance(v, str) and v.strip() for v in scope.values())
        or "as_of" not in payload
    ):
        raise ValueError("Scoped matching requires subject, project, transaction, purpose and as_of")
    as_of = date.fromisoformat(payload["as_of"]) if "as_of" in payload else None
    signals = observations(payload.get("signals", {}), scope, as_of)
    evidence = canonicalize(observations(payload.get("evidence", {}), scope, as_of), knowledge["condition_aliases"])
    intent = preference(payload, evidence, scope)
    entities = {r["id"]: r for group in ("products", "services") for r in knowledge[group]}
    common, product_evidence, by_product = {}, {}, {}
    for rule in knowledge["rules"]:
        product_id = rule["candidate"]
        e = entities[product_id]
        if not set(rule["signals"]).intersection(signals):
            continue
        if product_id not in common:
            policy = e["gate_policy"]
            used = canonicalize(evidence, policy["context_evidence_equivalences"])
            product_evidence[product_id] = used
            common[product_id] = diagnosed(used, policy["common"], policy["block_when_true"], policy["required_if"])
        result = material_path(rule, signals, product_evidence[product_id], common[product_id], e, intent, scope, payload, knowledge["categories"])
        if result is not None:
            by_product.setdefault(product_id, []).append(result)
    rows = [make_conclusion(entities[rid], options, common[rid], intent, entities, scope) for rid, options in by_product.items()]
    return sorted(rows, key=lambda r: (RANK[r["status"]], r["order"], r["candidate"]))


def opportunity_units(rows):
    """List one cash need per business context, with traceable alternative candidates."""
    units = {}
    for row in rows:
        if row["status"] in {"excluded", "research_only"}:
            continue
        p = row["recommendation_position"]
        scope = tuple(sorted((p["context"] or {}).items()))
        key = (scope, p["key"])
        unit = units.setdefault(key, {"scope":p["context"], "entry":p["key"], "lane":p["lane"],
                                     "net_gap_count":1 if p["lane"] == "cash_debt_candidates" else 0,
                                     "offers":[]})
        unit["offers"].append({"candidate":row["candidate"],"status":row["status"],"relations":p["relations"]})
    return list(units.values())


def legacy_projection(rows):
    added = {"scope", "triggered_rule_ids", "applicable_rule_ids", "resolution", "path_diagnostics",
             "common_evidence", "recommendation_position"}
    return [{k: v for k, v in row.items() if k not in added} for row in rows]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("--pack", type=Path, default=Path(__file__).resolve().parents[1])
    projection = parser.add_mutually_exclusive_group()
    projection.add_argument("--legacy-projection", action="store_true")
    projection.add_argument("--opportunity-units", action="store_true")
    args = parser.parse_args()
    knowledge = json.loads((args.pack / "data/knowledge.json").read_text())
    result = match(knowledge, json.loads(args.input.read_text()))
    if args.legacy_projection:
        result = legacy_projection(result)
    if args.opportunity_units:
        result = opportunity_units(result)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
