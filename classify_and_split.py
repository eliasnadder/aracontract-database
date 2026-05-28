"""
AraContract - Medium Risk Reclassification & Split
==================================================
1. Reclassifies medium-risk clauses to high/low based on keyword analysis
2. Removes medium risk level entirely
3. Splits into train/val/test with contract-aware stratification

Usage:
    python classify_and_split.py \
        --input dataset/aracontract_final.jsonl \
        --output dataset/aracontract_binary.jsonl \
        --outdir dataset/
"""

import json
import random
import hashlib
import argparse
import re
from pathlib import Path
from collections import Counter, defaultdict

# ─── Config ──────────────────────────────────────────────────────────────────
SPLIT_RATIOS = (0.70, 0.15, 0.15)   # train / val / test
MAX_CLASS_PCT = 0.35                  # hard cap per class
MIN_TEXT_LEN = 30                    # chars
JACCARD_THRESH = 0.85                  # dedup threshold
SEED = 42

VALID_TYPES = {
    "payment_financial", "duration_expiration", "termination",
    "penalties_damages", "dispute_resolution",
    "general_provisions", "party_obligations"
}

# ─── HIGH severity indicators ────────────────────────────────────────────────
HIGH_INDICATORS = [
    r"\b(liable|liability|responsible|responsibility)\b",
    r"\b(loss|damage|destruction|theft|harm)\b",
    r"\b(breach|violation|default|fail|failure)\b",
    r"\b(penalty|penalt|fine|forfeit)\b",
    r"\b(compensat|damages|indemnif)\b",
    r"\b(unlimited|uncapped)\b",
    r"\b(strict|absolute|irrevocable)\b",
    r"\b(without\s+(notice|cure|demand|warning))\b",
    r"\b(no\s+(notice|cure|prior))\b",
    r"\b(immediate|instant|forthwith)\b",
    r"\b(termination|cancel|void|terminate)\b",
    r"\b(insolvency|bankrupt|liquidat)\b",
    r"\b(guarantee|guarantor|surety)\b",
    r"\b(security\s+(interest|deposit)|collateral|pledge|lien)\b",
]

# ─── LOW severity indicators ─────────────────────────────────────────────────
LOW_INDICATORS = [
    r"\b(notice|notification|inform)\b",
    r"\b(written|writing|written\s+notice)\b",
    r"\b(agree|agreement|mutual|consent)\b",
    r"\b(subject\s+to|provided\s+that)\b",
    r"\b(may|might|could|optional)\b",
    r"\b(general|standard|typical|normal)\b",
    r"\b(procedural|administrative|formal)\b",
    r"\b(declare|declaration|statement)\b",
    r"\b(define|definition|meaning)\b",
    r"\b(interpret|construction|interpretation)\b",
    r"\b(entire\s+agreement|merger|integration)\b",
    r"\b(severab|amend|modify|modification)\b",
    r"\b(governing\s+law|jurisdiction|venue)\b",
    r"\b(effective\s+date|commencement|duration|term)\b",
]


def reclassify_risk(text: str, original_risk: str) -> str:
    """
    Reclassify risk level: medium → high or low.
    High and low remain unchanged.
    """
    if original_risk != "medium":
        return original_risk

    text_lower = text.lower()
    high_score = sum(1 for p in HIGH_INDICATORS if re.search(p, text_lower, re.IGNORECASE))
    low_score = sum(1 for p in LOW_INDICATORS if re.search(p, text_lower, re.IGNORECASE))

    if high_score > low_score and high_score >= 1:
        return "high"
    elif low_score > high_score and low_score >= 1:
        return "low"
    elif high_score > 0:
        return "high"
    else:
        return "low"


def uid(text: str) -> str:
    return hashlib.md5(text.encode()).hexdigest()


def shingles(text: str, k: int = 4) -> set:
    t = text.replace(" ", "")
    return {t[i:i+k] for i in range(len(t) - k + 1)}


def jaccard(a: set, b: set) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def normalize_record(rec: dict) -> dict | None:
    """Normalize record to standard schema with binary risk."""
    text = (rec.get("text") or rec.get("clause") or "").strip()
    if len(text) < MIN_TEXT_LEN:
        return None

    ctype = rec.get("type_clause", "")
    if ctype not in VALID_TYPES:
        return None

    original_risk = rec.get("risk_level", "low")
    new_risk = reclassify_risk(text, original_risk)

    return {
        "text":            text,
        "type_clause":     ctype,
        "risk_level":      new_risk,  # Now only "high" or "low"
        "risk_reason":     rec.get("risk_reason", ""),
        "language":        rec.get("language", "en"),
        "contract_id":     rec.get("contract_id", ""),
        "clause_position": rec.get("clause_position", 0),
        "total_clauses":   rec.get("total_clauses", 0),
    }


def load_jsonl(path: str) -> list[dict]:
    records = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                try:
                    records.append(json.loads(line))
                except json.JSONDecodeError:
                    pass
    return records


def deduplicate(records: list[dict]) -> list[dict]:
    """Exact hash dedup first, then Jaccard near-dedup."""
    print("  Running deduplication...")

    # 1. Exact dedup
    seen_hash = set()
    unique = []
    for r in records:
        h = uid(r["text"])
        if h not in seen_hash:
            seen_hash.add(h)
            unique.append(r)

    removed_exact = len(records) - len(unique)

    # 2. Jaccard near-dedup
    final = []
    shingle_cache = []

    for r in unique:
        s = shingles(r["text"])
        duplicate = False
        for prev_s in shingle_cache[-300:]:
            if jaccard(s, prev_s) >= JACCARD_THRESH:
                duplicate = True
                break
        if not duplicate:
            final.append(r)
            shingle_cache.append(s)

    removed_jaccard = len(unique) - len(final)
    print(f"  Removed exact duplicates : {removed_exact}")
    print(f"  Removed near-duplicates  : {removed_jaccard}")
    return final


def balance_report(records: list[dict], label: str = ""):
    total = len(records)
    type_counts = Counter(r["type_clause"] for r in records)
    risk_counts = Counter(r["risk_level"] for r in records)
    lang_counts = Counter(r["language"] for r in records)

    print(f"\n{'─'*52}")
    print(f"  {label}  ({total} records)")
    print(f"{'─'*52}")

    print("  Clause types:")
    for t, c in sorted(type_counts.items(), key=lambda x: -x[1]):
        bar = "█" * int(30 * c / total)
        flag = " ⚠ OVER CAP" if c/total > MAX_CLASS_PCT else ""
        print(f"    {t:<30} {c:>5}  {100*c/total:>5.1f}%  {bar}{flag}")

    print("\n  Risk levels (binary):")
    for t, c in risk_counts.most_common():
        print(f"    {t:<10} {c:>5}  ({100*c/total:.1f}%)")

    print("\n  Languages:")
    for t, c in lang_counts.most_common():
        print(f"    {t:<6} {c:>5}  ({100*c/total:.1f}%)")

    return type_counts, risk_counts


def stratified_split(records: list[dict], ratios: tuple) -> tuple:
    """
    Contract-aware split: all clauses from the same contract go to the
    same split (train/val/test) to prevent data leakage.
    """
    rng = random.Random(SEED)
    tr, vr, ter = ratios

    # Separate records with and without contract_id
    contract_records = defaultdict(list)   # contract_id → [records]
    standalone_records = defaultdict(list)  # (type_clause, language) → [records]

    for r in records:
        cid = r.get("contract_id", "")
        if cid:
            contract_records[cid].append(r)
        else:
            key = (r["type_clause"], r["language"])
            standalone_records[key].append(r)

    train, val, test = [], [], []

    # 1. Split contracts as whole units
    contract_groups = defaultdict(list)  # dominant_type → [contract_id]
    for cid, clauses in contract_records.items():
        type_counts = Counter(c["type_clause"] for c in clauses)
        dominant_type = type_counts.most_common(1)[0][0]
        contract_groups[dominant_type].append(cid)

    for dtype, cids in contract_groups.items():
        rng.shuffle(cids)
        n = len(cids)
        n_train = max(1, int(n * tr))
        n_val = max(0, int(n * vr))

        train_cids = cids[:n_train]
        val_cids = cids[n_train:n_train + n_val]
        test_cids = cids[n_train + n_val:]

        for cid in train_cids:
            train.extend(contract_records[cid])
        for cid in val_cids:
            val.extend(contract_records[cid])
        for cid in test_cids:
            test.extend(contract_records[cid])

    # 2. Split standalone records by type
    for key, items in standalone_records.items():
        rng.shuffle(items)
        n = len(items)
        n_train = max(1, int(n * tr))
        n_val = max(0, int(n * vr))

        train += items[:n_train]
        val += items[n_train:n_train + n_val]
        test += items[n_train + n_val:]

    rng.shuffle(train)
    rng.shuffle(val)
    rng.shuffle(test)

    # Verify no contract leakage
    _verify_no_leakage(train, val, test)

    return train, val, test


def _verify_no_leakage(train, val, test):
    """Verify that no contract_id appears in more than one split."""
    def get_cids(records):
        return {r["contract_id"] for r in records if r.get("contract_id")}

    train_cids = get_cids(train)
    val_cids = get_cids(val)
    test_cids = get_cids(test)

    tv = train_cids & val_cids
    tt = train_cids & test_cids
    vt = val_cids & test_cids

    if tv or tt or vt:
        print(f"  ⚠ CONTRACT LEAKAGE DETECTED!")
        if tv: print(f"    train ∩ val  : {len(tv)} contracts")
        if tt: print(f"    train ∩ test : {len(tt)} contracts")
        if vt: print(f"    val ∩ test   : {len(vt)} contracts")
    else:
        n_total = len(train_cids | val_cids | test_cids)
        print(f"  ✓ No contract leakage ({n_total} contracts cleanly split)")


def write_jsonl(records: list[dict], path: str):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        for r in records:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    print(f"  ✓ Written: {path}  ({len(records)} records)")


def main(input_path: str, output_path: str, outdir: str):
    import re  # Import here for reclassify_risk

    outdir = Path(outdir)
    outdir.mkdir(parents=True, exist_ok=True)

    print("=" * 52)
    print("AraContract - Binary Risk Classification & Split")
    print("=" * 52)

    # Load & reclassify
    print(f"\n[1/4] Loading data: {input_path}")
    raw_records = load_jsonl(input_path)
    print(f"  Loaded {len(raw_records)} records")

    # Count original risk distribution
    original_counts = Counter(r.get("risk_level", "low") for r in raw_records)
    print(f"  Original risk distribution:")
    for risk, count in original_counts.most_common():
        print(f"    {risk}: {count}")

    # Normalize and reclassify
    print(f"\n[2/4] Reclassifying medium → high/low")
    normalized = [normalize_record(r) for r in raw_records]
    normalized = [r for r in normalized if r is not None]

    # Deduplicate
    deduped = deduplicate(normalized)
    print(f"  After reclassification: {len(deduped)} records")

    # New risk distribution
    new_counts = Counter(r["risk_level"] for r in deduped)
    print(f"  New risk distribution (binary):")
    for risk, count in new_counts.most_common():
        print(f"    {risk}: {count}")

    # Write binary dataset
    print(f"\n[3/4] Writing binary risk dataset")
    write_jsonl(deduped, output_path)

    # Balance report
    balance_report(deduped, "BINARY DATASET")

    # Split
    print(f"\n[4/4] Stratified 70/15/15 split")
    train, val, test = stratified_split(deduped, SPLIT_RATIOS)

    write_jsonl(train, outdir / "aracontract_train.jsonl")
    write_jsonl(val,   outdir / "aracontract_val.jsonl")
    write_jsonl(test,  outdir / "aracontract_test.jsonl")

    # Stats
    type_counts, risk_counts = balance_report(train, "TRAIN SPLIT")

    stats = {
        "total":        len(deduped),
        "train":        len(train),
        "val":          len(val),
        "test":         len(test),
        "splits":       {"train": 0.70, "val": 0.15, "test": 0.15},
        "clause_types": dict(Counter(r["type_clause"] for r in deduped)),
        "risk_levels":  dict(Counter(r["risk_level"] for r in deduped)),
    }

    stats_path = outdir / "aracontract_binary_stats.json"
    with open(stats_path, "w", encoding="utf-8") as f:
        json.dump(stats, f, ensure_ascii=False, indent=2)
    print(f"\n  ✓ Stats written: {stats_path}")

    print("\n" + "=" * 52)
    print("  Classification & split complete.")
    print(f"  Final corpus: {stats['total']} clauses (binary risk)")
    print(f"  Train: {stats['train']}  Val: {stats['val']}  Test: {stats['test']}")
    print("=" * 52)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", required=True, help="Input JSONL file")
    parser.add_argument("--output", required=True, help="Output binary JSONL file")
    parser.add_argument("--outdir", default="dataset/", help="Output directory")
    args = parser.parse_args()

    main(args.input, args.output, args.outdir)