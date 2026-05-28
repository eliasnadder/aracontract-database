"""
classify_medium_risk.py
-----------------------
Classifies type_clause values in risk_level=medium into high or low.
Analyzes patterns in medium-risk clauses and reclassifies them based on
keyword severity indicators.
"""

import json
import re
from collections import Counter, defaultdict
from pathlib import Path


# ─────────────────────────────────────────────────────────────────────────────
# HIGH severity indicators within medium risk
# ─────────────────────────────────────────────────────────────────────────────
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

# ─────────────────────────────────────────────────────────────────────────────
# LOW severity indicators within medium risk
# ─────────────────────────────────────────────────────────────────────────────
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


def classify_medium_clause(text: str) -> tuple[str, str]:
    """
    Classify a medium-risk clause as high or low.
    Returns: (classification, reason)
    """
    text_lower = text.lower()

    high_score = 0
    low_score = 0
    matched_high = []
    matched_low = []

    # Count high severity matches
    for pattern in HIGH_INDICATORS:
        if re.search(pattern, text_lower, re.IGNORECASE):
            high_score += 1
            matched_high.append(pattern)

    # Count low severity matches
    for pattern in LOW_INDICATORS:
        if re.search(pattern, text_lower, re.IGNORECASE):
            low_score += 1
            matched_low.append(pattern)

    # Decision logic
    if high_score > low_score and high_score >= 1:
        return ("high", f"High indicators: {len(matched_high)}")
    elif low_score > high_score and low_score >= 1:
        return ("low", f"Low indicators: {len(matched_low)}")
    elif high_score > 0:
        return ("high", f"Weak high signals: {len(matched_high)}")
    else:
        return ("low", "No strong indicators - defaulting to low")


def classify_medium_risk(input_path: str, output_path: str | None = None) -> dict:
    """
    Read JSONL file, classify medium-risk clauses, return statistics.

    Args:
        input_path: Path to input JSONL file
        output_path: Optional path to write classified results

    Returns:
        Dictionary with classification statistics and examples
    """
    input_file = Path(input_path)
    if not input_file.exists():
        raise FileNotFoundError(f"Input file not found: {input_path}")

    # Load records
    records = []
    with input_file.open(encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                records.append(json.loads(line))
            except json.JSONDecodeError:
                continue

    print(f"Read {len(records)} records from {input_path}")

    # Filter medium risk records
    medium_records = [r for r in records if r.get("risk_level") == "medium"]
    print(f"Found {len(medium_records)} medium-risk clauses\n")

    if not medium_records:
        return {"error": "No medium-risk clauses found"}

    # Classify each medium clause
    results = {
        "high": [],
        "low": [],
    }

    type_clause_classification = defaultdict(lambda: {"high": 0, "low": 0})

    for rec in medium_records:
        classification, reason = classify_medium_clause(rec.get("text", ""))
        type_clause = rec.get("type_clause", "unknown")

        type_clause_classification[type_clause][classification] += 1

        results[classification].append({
            "type_clause": type_clause,
            "text": rec.get("text", "")[:200],
            "original_risk": rec.get("risk_level"),
            "classification": classification,
            "reason": reason,
        })

    # Aggregate by type_clause
    type_clause_summary = {}
    for tc, counts in type_clause_classification.items():
        total = counts["high"] + counts["low"]
        high_pct = counts["high"] / total * 100 if total > 0 else 0
        low_pct = counts["low"] / total * 100 if total > 0 else 0

        # Determine overall classification based on majority
        if counts["high"] > counts["low"]:
            overall = "HIGH"
        elif counts["low"] > counts["high"]:
            overall = "LOW"
        else:
            overall = "MIXED"

        type_clause_summary[tc] = {
            "total_medium": total,
            "classified_high": counts["high"],
            "classified_low": counts["low"],
            "high_percentage": round(high_pct, 1),
            "low_percentage": round(low_pct, 1),
            "overall_classification": overall,
        }

    # Build summary
    summary = {
        "total_medium_risk": len(medium_records),
        "classified_as_high": len(results["high"]),
        "classified_as_low": len(results["low"]),
        "type_clause_summary": type_clause_summary,
    }

    # Write output if requested
    if output_path:
        output_file = Path(output_path)
        with output_file.open("w", encoding="utf-8") as f:
            f.write("# Classification Results\n\n")
            f.write(f"## Summary\n\n")
            f.write(f"- Total medium-risk clauses: {summary['total_medium_risk']}\n")
            f.write(f"- Classified as HIGH: {summary['classified_as_high']}\n")
            f.write(f"- Classified as LOW: {summary['classified_as_low']}\n\n")

            f.write("## Type Clause Classifications\n\n")
            f.write("| Type Clause | Total (Medium) | High | Low | High % | Low % | Overall |\n")
            f.write("|-------------|----------------|------|-----|--------|-------|---------|\n")
            for tc, stats in sorted(type_clause_summary.items()):
                f.write(
                    f"| {tc} | {stats['total_medium']} | {stats['classified_high']} | "
                    f"{stats['classified_low']} | {stats['high_percentage']}% | "
                    f"{stats['low_percentage']}% | {stats['overall_classification']} |\n"
                )

            f.write("\n## Examples - Classified HIGH\n\n")
            for item in results["high"][:10]:
                f.write(f"**Type:** {item['type_clause']}\n")
                f.write(f"**Reason:** {item['reason']}\n")
                f.write(f"**Text:** {item['text']}...\n\n")

            f.write("\n## Examples - Classified LOW\n\n")
            for item in results["low"][:10]:
                f.write(f"**Type:** {item['type_clause']}\n")
                f.write(f"**Reason:** {item['reason']}\n")
                f.write(f"**Text:** {item['text']}...\n\n")

        print(f"Written to {output_path}\n")

    # Print summary
    print("=" * 60)
    print("CLASSIFICATION SUMMARY")
    print("=" * 60)
    print(f"Total medium-risk clauses: {summary['total_medium_risk']}")
    print(f"Classified as HIGH: {summary['classified_as_high']}")
    print(f"Classified as LOW: {summary['classified_as_low']}")
    print()
    print("TYPE CLAUSE BREAKDOWN:")
    print("-" * 60)
    for tc, stats in sorted(type_clause_summary.items(), key=lambda x: x[1]["total_medium"], reverse=True):
        print(f"\n  {tc}:")
        print(f"    Total in medium: {stats['total_medium']}")
        print(f"    → HIGH: {stats['classified_high']} ({stats['high_percentage']}%)")
        print(f"    → LOW: {stats['classified_low']} ({stats['low_percentage']}%)")
        print(f"    Overall: {stats['overall_classification']}")

    return summary


def get_reclassified_type_clauses(input_path: str) -> dict[str, str]:
    """
    Returns a dictionary mapping type_clause values to their
    HIGH or LOW classification based on medium-risk analysis.
    """
    summary = classify_medium_risk(input_path)

    if "type_clause_summary" not in summary:
        return {}

    recommendations = {}
    for tc, stats in summary["type_clause_summary"].items():
        if stats["high_percentage"] >= 60:
            recommendations[tc] = "HIGH"
        elif stats["low_percentage"] >= 60:
            recommendations[tc] = "LOW"
        else:
            recommendations[tc] = f"MIXED (high={stats['high_percentage']}%, low={stats['low_percentage']}%)"

    print("\n" + "=" * 60)
    print("TYPE CLAUSE RECOMMENDATIONS")
    print("=" * 60)
    for tc, classification in sorted(recommendations.items()):
        print(f"  {tc}: {classification}")

    return recommendations


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(
        description="Classify medium-risk type_clause into high or low"
    )
    parser.add_argument(
        "--input",
        default="arabic_phase3.jsonl",
        help="Path to input JSONL file",
    )
    parser.add_argument(
        "--output",
        help="Optional path to write classification report (markdown)",
    )
    parser.add_argument(
        "--recommendations",
        action="store_true",
        help="Print type_clause classification recommendations",
    )

    args = parser.parse_args()

    if args.recommendations:
        get_reclassified_type_clauses(args.input)
    else:
        classify_medium_risk(args.input, args.output)