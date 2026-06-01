"""
AraContract Phase 4 - Final Dataset Merge
Combines:
  - cuad_phase2_fixed.jsonl  (4,777 English clauses, CUAD + UNFAIR-ToS risk)
  - arabic_phase3.jsonl       (731 Arabic clauses, Syrian contracts)

Outputs:
  - aracontract_final.jsonl        (all records, normalized schema)
  - aracontract_train.jsonl
  - aracontract_val.jsonl
  - aracontract_test.jsonl
  - aracontract_stats.json

Usage:
    python phase4_merge.py \
        --cuad   claude/cuad_phase2_fixed.jsonl \
        --arabic arabic_phase3.jsonl \
        --outdir claude/
"""

import json
import random
import argparse
import hashlib
from pathlib import Path
from collections import Counter

# ─── Config ──────────────────────────────────────────────────────────────────
SPLIT_RATIOS = (0.70, 0.15, 0.15)   # train / val / test
MAX_CLASS_PCT = 0.35                  # hard cap per class
MIN_TEXT_LEN = 30                    # chars
JACCARD_THRESH = 0.85                  # dedup threshold
SEED = 42

VALID_TYPES = {
    "payment_financial",
    "duration_expiration",
    "termination",
    "penalties_damages",
    "dispute_resolution",
    "general_provisions",
    "party_obligations_a",
    "party_obligations_b",
}
VALID_RISKS = {"high", "medium", "low"}


# ─── Helpers ─────────────────────────────────────────────────────────────────

def uid(text: str) -> str:
    return hashlib.md5(text.encode()).hexdigest()


def shingles(text: str, k: int = 4) -> set:
    t = text.replace(" ", "")
    return {t[i:i+k] for i in range(len(t) - k + 1)}


def jaccard(a: set, b: set) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def normalize_cuad(rec: dict) -> dict | None:
    # Try all possible text field names
    text = (rec.get("text") or rec.get("clause") or
            rec.get("text_clause") or "").strip()
    if len(text) < MIN_TEXT_LEN:
        return None

    # Try all possible type field names
    ctype = (rec.get("clause_type") or rec.get("label") or
             rec.get("clause_type") or "")
    if ctype not in VALID_TYPES:
        return None

    risk = rec.get("risk_level", "low")
    if risk not in VALID_RISKS:
        risk = "low"

    return {
        "text":             text,
        "clause_type":      ctype,
        "risk_level":       risk,
        "risk_reason":      rec.get("risk_reason", ""),
        # "source":           rec.get("source", "cuad"),
        "language":         rec.get("language", "en"),
        "contract_id":      rec.get("contract_id", ""),
        "clause_position":  rec.get("clause_position", 0),
        "total_clauses":    rec.get("total_clauses", 0),
        "parent_article_num": rec.get("parent_article_num", None),
        "sub_clause":       rec.get("sub_clause", ""),
    }


def normalize_arabic(rec: dict) -> dict | None:
    """Normalize an Arabic Phase-3 record to AraContract schema."""
    text = str(rec.get("text", "")).strip()
    if len(text) < MIN_TEXT_LEN:
        return None

    ctype = rec.get("clause_type", "")
    if ctype not in VALID_TYPES:
        return None

    risk = rec.get("risk_level", "low")
    if risk not in VALID_RISKS:
        risk = "low"

    result = {
        "text":             text,
        "clause_type":      ctype,
        "risk_level":       risk,
        "risk_reason":      rec.get("risk_reason", ""),
        # "source":           rec.get("source", "syrian-lawyer"),
        "language":         "ar",
        "contract_id":      rec.get("contract_id", ""),
        "clause_position":  rec.get("clause_position", 0),
        "total_clauses":    rec.get("total_clauses", 0),
        "parent_article_num": rec.get("parent_article_num", None),
        "sub_clause":       rec.get("sub_clause", ""),
    }
    return result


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


# ─── Deduplication ───────────────────────────────────────────────────────────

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

    # 2. Jaccard near-dedup (bucket by language to avoid cross-lang false positives)
    # Group into buckets of ~200 for efficiency
    final = []
    shingle_cache = []

    for r in unique:
        s = shingles(r["text"])
        duplicate = False
        # Only compare against last 300 (sliding window)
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


# ─── Class Balance Check ─────────────────────────────────────────────────────

def balance_report(records: list[dict], label: str = ""):
    total = len(records)
    type_counts = Counter(r["clause_type"] for r in records)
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

    print("\n  Risk levels:")
    for t, c in risk_counts.most_common():
        print(f"    {t:<10} {c:>5}  ({100*c/total:.1f}%)")

    print("\n  Languages:")
    for t, c in lang_counts.most_common():
        print(f"    {t:<6} {c:>5}  ({100*c/total:.1f}%)")

    return type_counts, risk_counts


# ─── Contract-Aware Stratified Split ─────────────────────────────────────────

def stratified_split(records: list[dict], ratios: tuple) -> tuple:
    """
    Contract-aware split: all clauses from the same contract go to the
    same split (train/val/test) to prevent data leakage.

    For Arabic records with contract_id, we split by contract.
    For CUAD/English records (no contract_id), we split by individual clause
    preserving type_clause distribution.

    Returns (train, val, test).
    """
    from collections import defaultdict
    rng = random.Random(SEED)
    tr, vr, _ter = ratios

    # Separate records with and without contract_id
    contract_records = defaultdict(list)   # contract_id → [records]
    # (type_clause, language) → [records]
    standalone_records = defaultdict(list)

    for r in records:
        cid = r.get("contract_id", "")
        if cid:
            contract_records[cid].append(r)
        else:
            key = (r["clause_type"], r["language"])
            standalone_records[key].append(r)

    train, val, test = [], [], []

    # ── 1. Split contracts as whole units ─────────────────────────
    # Group contracts by their dominant clause type for stratification
    contract_groups = defaultdict(list)  # dominant_type → [contract_id]
    for cid, clauses in contract_records.items():
        type_counts = Counter(c["clause_type"] for c in clauses)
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

    # ── 2. Split standalone records (CUAD) by type ───────────────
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

    # ── Verify no contract leakage ───────────────────────────────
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
        if tv:
            print(f"    train ∩ val  : {len(tv)} contracts")
        if tt:
            print(f"    train ∩ test : {len(tt)} contracts")
        if vt:
            print(f"    val ∩ test   : {len(vt)} contracts")
    else:
        n_total = len(train_cids | val_cids | test_cids)
        print(f"  ✓ No contract leakage ({n_total} contracts cleanly split)")


# ─── Write JSONL ─────────────────────────────────────────────────────────────

def write_jsonl(records: list[dict], path: str):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        for r in records:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    print(f"  ✓ Written: {path}  ({len(records)} records)")


# ─── Main ────────────────────────────────────────────────────────────────────

def main(cuad_path: str, arabic_path: str, outdir: str):
    outdir = Path(outdir)
    outdir.mkdir(parents=True, exist_ok=True)

    print("=" * 52)
    print("AraContract Phase 4 — Final Merge")
    print("=" * 52)

    # ── Load & normalize ──────────────────────────────────
    print(f"\n[1/5] Loading CUAD data: {cuad_path}")
    cuad_raw = load_jsonl(cuad_path)
    cuad_records = [normalize_cuad(r) for r in cuad_raw]
    cuad_records = [r for r in cuad_records if r is not None]
    print(
        f"  Loaded {len(cuad_raw)} → kept {len(cuad_records)} after normalization")

    print(f"\n[2/5] Loading Arabic data: {arabic_path}")
    arabic_raw = load_jsonl(arabic_path)
    arabic_records = [normalize_arabic(r) for r in arabic_raw]
    arabic_records = [r for r in arabic_records if r is not None]
    print(
        f"  Loaded {len(arabic_raw)} → kept {len(arabic_records)} after normalization")

    # ── Merge ─────────────────────────────────────────────
    print(f"\n[3/5] Merging datasets")
    all_records = cuad_records + arabic_records
    print(f"  Total before dedup: {len(all_records)}")
    all_records = deduplicate(all_records)
    print(f"  Total after dedup : {len(all_records)}")

    balance_report(all_records, "MERGED DATASET")

    # ── Write full dataset ─────────────────────────────────
    print(f"\n[4/5] Writing final dataset")
    write_jsonl(all_records, outdir / "aracontract_final.jsonl")

    # ── Split ─────────────────────────────────────────────
    print(f"\n[5/5] Stratified 70/15/15 split")
    train, val, test = stratified_split(all_records, SPLIT_RATIOS)

    write_jsonl(train, outdir / "aracontract_train.jsonl")
    write_jsonl(val,   outdir / "aracontract_val.jsonl")
    write_jsonl(test,  outdir / "aracontract_test.jsonl")

    # ── Summary stats ─────────────────────────────────────
    type_counts, risk_counts = balance_report(train, "TRAIN SPLIT")

    stats = {
        "total":   len(all_records),
        "train":   len(train),
        "val":     len(val),
        "test":    len(test),
        "splits":  {"train": 0.70, "val": 0.15, "test": 0.15},
        # "languages": dict(Counter(r["language"] for r in all_records)),
        "clause_types": dict(Counter(r["clause_type"] for r in all_records)),
        "risk_levels": dict(Counter(r["risk_level"] for r in all_records)),
        # "sources": {
        #     "cuad_en": len(cuad_records),
        #     "syrian_ar": len(arabic_records),
        # },
    }

    stats_path = outdir / "aracontract_stats.json"
    with open(stats_path, "w", encoding="utf-8") as f:
        json.dump(stats, f, ensure_ascii=False, indent=2)
    print(f"\n  ✓ Stats written: {stats_path}")

    print("\n" + "=" * 52)
    print("  Phase 4 complete.")
    print(f"  Final corpus: {stats['total']} clauses")
    print(
        f"  Train: {stats['train']}  Val: {stats['val']}  Test: {stats['test']}")
    print("=" * 52)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--cuad",    required=True,
                        help="Path to cuad_phase2.jsonl")
    parser.add_argument("--arabic",  required=True,
                        help="Path to arabic_phase3.jsonl")
    parser.add_argument("--outdir",  default="dataset/",
                        help="Output directory")
    args = parser.parse_args()

    main(args.cuad, args.arabic, args.outdir)
