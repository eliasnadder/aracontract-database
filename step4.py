"""
AraContract Phase 3 - Arabic Contract Clause Extractor & Classifier
Processes scraped Syrian legal contracts → JSONL in AraContract schema

Sub-clause strategy: HYBRID
  • When an article contains sub-clause markers (أ-, ب-, ج-, ...) it is split
    into N individual records — one per sub-clause.
  • Each sub-clause record gets the article preamble (text before the first
    marker) prepended for classification context.
  • parent_article_num and sub_clause fields record the linkage.
  • When the same article number appears multiple times with DIFFERENT content
    (e.g. المادة 5 × 3 in investment contracts) all instances are kept;
    hash-based dedup ignores them because the text differs.

Usage:
    python step4.py \
        --input scrap/contracts_dataset \
        --output arabic_phase3.jsonl \
        --manifest scrap/contracts_dataset/manifest.json
"""

import os
import re
import json
import hashlib
import argparse
import unicodedata
from pathlib import Path
from collections import Counter


# ─────────────────────────────────────────────────────────────────────────────
# 1.  CLAUSE TYPE RULES
# ─────────────────────────────────────────────────────────────────────────────

CLAUSE_RULES = {
    "payment_financial": {
        "keywords": [
            "ثمن", "مبلغ", "دفع", "سداد", "قسط", "أقساط", "دفعة", "رصيد",
            "قبض", "نقدي", "ليرة", "أجر", "أتعاب", "تعويض", "غرامة مالية",
            "فائدة", "عوض", "ربح", "خسارة", "كلفة", "نفقة", "رسم", "ضريبة",
            "إيراد", "واردات", "مصاريف", "استوفى", "أبرأ ذمته", "براءة ذمة",
            "مخالصة", "دخل دائم", "مرتب", "إيجار", "أجارة", "بدل",
        ],
        "weight": 1.0,
    },
    "duration_expiration": {
        "keywords": [
            "مدة", "سنة", "شهر", "يوم", "اعتباراً من", "لغاية", "ينتهي",
            "انقضاء", "أجل", "موعد", "تاريخ", "فترة", "استحقاق", "بتاريخ",
            "طيلة", "حتى", "بغاية", "مستحق", "حلول أجل", "مدة العقد",
            "التجديد", "قابلة للتجديد",
        ],
        "weight": 1.0,
    },
    "termination": {
        "keywords": [
            "فسخ", "إنهاء", "إقالة", "إلغاء", "مفسوخ", "انتهاء", "حل",
            "استرداد", "رد", "استعادة", "تنهي", "تنتهي", "إبطال",
            "اعتبار العقد مفسوخاً", "اعتزال", "تنازل", "خروج", "رجوع عن",
            "الرجوع", "استباحة الفسخ", "طائلة الفسخ",
        ],
        "weight": 1.0,
    },
    "penalties_damages": {
        "keywords": [
            "غرامة", "تعويض", "ضرر", "خسارة", "تأخير", "جزاء", "عقوبة",
            "مسؤولية", "يلزم", "التزم بتعويض", "تبعة", "إهمال", "ضمان",
            "هلاك", "تلف", "عطب", "فقد", "سرقة", "إساءة ائتمان",
            "يكون مسؤولاً", "يتحمل", "يعوض", "طائلة",
        ],
        "weight": 1.0,
    },
    "dispute_resolution": {
        "keywords": [
            "محكمة", "قضاء", "تحكيم", "نزاع", "خلاف", "اختصاص", "دعوى",
            "تنفيذ", "دائرة التنفيذ", "حكم", "استئناف", "نقض", "طعن",
            "قاضي", "موطن مختار", "مختصة", "اتفاق التحكيم", "محاكم مدينة",
            "الحصول على حكم قضائي", "مراجعة القضاء",
        ],
        "weight": 1.0,
    },
    "general_provisions": {
        "keywords": [
            "مقدمة هذا العقد جزءاً", "تعتبر مقدمة", "نظم هذا العقد",
            "نسختين", "احتفظ", "قرئت عليه", "الأهلية", "شرعاً وقانوناً",
            "موطن مختار", "التبليغ", "إخطار", "بريد", "توقيع", "بكامل الأهلية",
            "اتخذ", "موطناً مختاراً", "تفهم مندرجاتها", "إثباتاً لذلك",
        ],
        "weight": 0.8,
    },
    "party_obligations_a": {
        "keywords": [
            # Explicit Party-A markers
            "الفريق الأول", "الطرف الأول", "البائع", "المؤجر", "المقاول",
            "المورد", "الكفيل", "الموكل", "المعير",
            # Shared obligation verbs (used when Party A is mentioned)
            "التزم", "يلتزم", "تعهد", "يتعهد", "على عاتق", "واجب",
            "يجب", "مكلف", "مسؤول", "حق", "حقوق", "صلاحية", "يحق",
            "أقر", "إقرار", "يقر", "ضمن", "كفل", "قبل", "وكّل",
            "تفويض", "أحل محله", "شروط", "بند",
        ],
        "weight": 0.9,
    },
    "party_obligations_b": {
        "keywords": [
            # Explicit Party-B markers
            "الفريق الثاني", "الطرف الثاني", "المشتري", "المستأجر", "صاحب العمل",
            "المتعاقد", "المكفول", "الوكيل", "المستعير",
            # Shared obligation verbs (used when Party B is mentioned)
            "التزم", "يلتزم", "تعهد", "يتعهد", "على عاتق", "واجب",
            "يجب", "مكلف", "مسؤول", "حق", "حقوق", "صلاحية", "يحق",
            "أقر", "إقرار", "يقر", "ضمن", "كفل", "قبل", "وكّل",
            "تفويض", "أحل محله", "شروط", "بند",
        ],
        "weight": 0.9,
    },
}


# ─────────────────────────────────────────────────────────────────────────────
# 2.  RISK RULES
# ─────────────────────────────────────────────────────────────────────────────

RISK_RULES = [
    ("high", r"(مفسوخ|فسخ العقد|يعتبر مفسوخاً)", "فسخ تلقائي - مخاطرة عالية"),
    ("high", r"(ضمان.*هلاك|مسؤول.*هلاك)", "ضمان الهلاك - مخاطرة عالية"),
    ("high", r"(إفلاس|إعسار)", "حالة إفلاس أو إعسار - مخاطرة عالية"),
    ("high", r"(?<!\bال)مدين(?!ة|ي|ا)", "مديونية - مخاطرة عالية"),
    ("high", r"(حجز.*أموال|تنفيذ.*جبري)", "تنفيذ جبري - مخاطرة عالية"),
    ("high", r"(دونما حاجة.*حكم قضائي|بلا.*أعذار)", "شرط دون إنذار - مخاطرة عالية"),
    ("high", r"(مسؤولية.*جزائية|ملاحقة.*جزائية)", "مسؤولية جزائية - مخاطرة عالية"),
    ("high", r"(إساءة ائتمان)", "إساءة ائتمان - مخاطرة عالية"),
    ("high", r"(تعويض.*عن كل يوم تأخير)", "غرامة يومية - مخاطرة عالية"),

    ("medium", r"(غرامة|تعويض|يلتزم.*بدفع)", "غرامة أو تعويض - مخاطرة متوسطة"),
    ("medium", r"(أجل|استحقاق|موعد.*دفع)", "شرط أجل - مخاطرة متوسطة"),
    ("medium", r"(رهن|تأمين.*عقاري|ضمان عيني)", "ضمان عيني - مخاطرة متوسطة"),
    ("medium", r"(إشارة.*تأمين|حجز احتياطي)", "حجز احتياطي - مخاطرة متوسطة"),
    ("medium", r"(فائدة.*%|نسبة.*فائدة)", "فائدة مالية - مخاطرة متوسطة"),
    ("medium", r"(تنازل.*حق|إسقاط.*حق)", "تنازل عن حق - مخاطرة متوسطة"),
    ("medium", r"(اشتراط|شرط.*فاسخ)", "شرط خاص - مخاطرة متوسطة"),

    ("low", r"(مقدمة|نظم هذا العقد|احتفظ كل)", "بند إجرائي - مخاطرة منخفضة"),
    ("low", r"(أقر.*بكامل الأهلية|شرعاً وقانوناً)", "إقرار أهلية - مخاطرة منخفضة"),
    ("low", r"(قرئت عليه|نسختين|موطناً مختاراً)", "بند شكلي - مخاطرة منخفضة"),
    ("low", r"(وكالة|تفويض|توكيل)", "وكالة عادية - مخاطرة منخفضة"),
]

DEFAULT_RISK = ("low", "بند عام - مخاطرة منخفضة")


# ─────────────────────────────────────────────────────────────────────────────
# 3.  CATEGORY → CLAUSE TYPE BIAS
# ─────────────────────────────────────────────────────────────────────────────

CATEGORY_BIAS = {
    "القرض": {"payment_financial": 2.0, "duration_expiration": 1.5},
    "الإيجار": {"payment_financial": 2.0, "duration_expiration": 2.0, "termination": 1.5},
    "الكفالة": {"party_obligations_a": 2.0, "party_obligations_b": 2.0, "payment_financial": 1.5},
    "الصلح": {"dispute_resolution": 2.0, "termination": 1.5},
    "الحراسة": {"party_obligations_a": 2.0, "party_obligations_b": 2.0, "duration_expiration": 1.5},
    "الهبة": {"party_obligations_a": 1.5, "party_obligations_b": 1.5, "termination": 1.5},
    "الوديعة": {"party_obligations_a": 2.0, "party_obligations_b": 2.0, "penalties_damages": 1.5},
    "الوكالة": {"party_obligations_a": 2.0, "party_obligations_b": 2.0, "general_provisions": 1.5},
    "المقايضة": {"payment_financial": 1.5, "party_obligations_a": 1.5, "party_obligations_b": 1.5},
    "الدخل الدائم": {"payment_financial": 2.0, "duration_expiration": 2.0},
    "المرتب مدى الحياة": {"payment_financial": 2.0, "duration_expiration": 2.0},
    "البيوع العقارية": {"payment_financial": 2.0, "termination": 1.5},
    "بيع المنقولات": {"payment_financial": 2.0, "party_obligations_a": 1.5, "party_obligations_b": 1.5},
    "بيع التركة": {"party_obligations_a": 2.0, "party_obligations_b": 2.0, "payment_financial": 1.5},
    "القسمة والملكية الشائعة": {"party_obligations_a": 2.0, "party_obligations_b": 2.0, "duration_expiration": 1.5},
}


# ─────────────────────────────────────────────────────────────────────────────
# 4.  SUB-CLAUSE SPLITTING (HYBRID STRATEGY)
#
#     Arabic letter sub-clause markers: أ-, ب-, ج-, د-, هـ-, و-, ز-, ح-, ط-
#     Pattern matches at the start of a line (or start of string) followed by
#     an Arabic letter and a hyphen/dash.  Inline references like "/أ/" are
#     intentionally NOT matched because they don't sit at a line start.
# ─────────────────────────────────────────────────────────────────────────────

_SUBCLAUSE_LETTERS = "أبجدهوزحط"
_SUBCLAUSE_PATTERN = re.compile(
    rf"(?:^|\n)[ \t]*([{_SUBCLAUSE_LETTERS}])[ \t]*[-–—][ \t]*(?=\S)",
    re.UNICODE | re.MULTILINE,
)


def split_subclauses(article_text: str, article_num: str) -> list[dict]:
    """
    Hybrid sub-clause splitting.

    If the article text contains Arabic letter sub-clause markers (أ-, ب-, ج- …)
    the article is split into one record per sub-clause.  Each record gets the
    article preamble (text before the first marker) prepended for context.

    If no markers are found the article is returned as a single record.

    Each returned dict contains:
        article_num         — "3_أ" for sub-clauses, "3" for whole articles
        parent_article_num  — original article num ("3") or None
        sub_clause          — sub-clause letter ("أ") or ""
        text                — clause text ready for classification
    """
    matches = list(_SUBCLAUSE_PATTERN.finditer(article_text))

    # ── No sub-clauses: return article as-is ──────────────────────────────
    if not matches:
        return [
            {
                "article_num": article_num,
                "parent_article_num": None,
                "sub_clause": "",
                "text": article_text,
            }
        ]

    # ── Preamble: article header before the first marker ─────────────────
    preamble = article_text[: matches[0].start()].strip()

    results = []
    for i, m in enumerate(matches):
        sub_letter = m.group(1)

        # Body runs from end of this marker to start of next (or end of text)
        body_start = m.end()
        body_end = matches[i + 1].start() if i + \
            1 < len(matches) else len(article_text)
        sub_body = article_text[body_start:body_end].strip()

        # Hybrid: prepend preamble so the classifier has full context
        if preamble and len(preamble) >= 10:
            full_text = f"{preamble}\n{sub_letter}- {sub_body}"
        else:
            full_text = f"{sub_letter}- {sub_body}"

        results.append(
            {
                "article_num": f"{article_num}_{sub_letter}",
                "parent_article_num": article_num,
                "sub_clause": sub_letter,
                "text": full_text.strip(),
            }
        )

    return results


# ─────────────────────────────────────────────────────────────────────────────
# 5.  TEXT NORMALIZATION & CLEANING
# ─────────────────────────────────────────────────────────────────────────────

def normalize_arabic(text: str) -> str:
    text = unicodedata.normalize("NFKC", text)
    text = re.sub(r"[\u064B-\u065F\u0670]", "", text)
    text = text.replace("أ", "ا").replace("إ", "ا").replace("آ", "ا")
    text = text.replace("ى", "ي")
    return text


def clean_clause_text(text: str) -> str:
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    text = re.sub(r"https?://\S+", "", text)
    text = re.sub(r"\*{1,2}([^*]*)\*{1,2}", r"\1", text)
    text = re.sub(r"^#{1,6}\s+", "", text, flags=re.MULTILINE)
    text = re.sub(r"[—–\-]{5,}", "", text)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


# ─────────────────────────────────────────────────────────────────────────────
# 6.  CORE EXTRACTION LOGIC
# ─────────────────────────────────────────────────────────────────────────────

_CONTRACT_BOUNDARY = re.compile(
    r"^#{1,2}\s+\*{0,2}\s*(?:عقد|صيغة|نموذج|إنذار)",
    re.MULTILINE | re.UNICODE,
)

_ARTICLE_PATTERN = re.compile(
    r"(?:المادة\s*[\d١٢٣٤٥٦٧٨٩٠]+\s*[-–—]?\s*)",
    re.UNICODE,
)


def _extract_articles_single(text: str) -> list[dict]:
    """
    Extract individual articles (المادة N) from a single contract text.

    Note: If المادة N appears more than once with DIFFERENT content (e.g. the
    same number is accidentally reused for distinct payment clauses) ALL
    instances are kept.  Hash-based dedup in process_dataset() handles
    genuine duplicates by content, not by article number.
    """
    matches = list(_ARTICLE_PATTERN.finditer(text))
    if not matches:
        return []

    articles = []
    for i, m in enumerate(matches):
        start = m.start()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        article_text = text[start:end].strip()
        num_match = re.search(r"[\d١٢٣٤٥٦٧٨٩٠]+", m.group())
        num = num_match.group() if num_match else str(i + 1)
        articles.append({"article_num": num, "text": article_text})

    return articles


def extract_articles(text: str) -> list[dict]:
    boundary_matches = list(_CONTRACT_BOUNDARY.finditer(text))

    if len(boundary_matches) > 1:
        all_articles = []
        for i, bm in enumerate(boundary_matches):
            start = bm.start()
            end = boundary_matches[i + 1].start() if i + \
                1 < len(boundary_matches) else len(text)
            sub_text = text[start:end]
            all_articles.extend(_extract_articles_single(sub_text))

        if boundary_matches[0].start() > 0:
            preamble = text[: boundary_matches[0].start()]
            all_articles = _extract_articles_single(preamble) + all_articles

        return all_articles

    return _extract_articles_single(text)


# ── Party-A / Party-B explicit-mention signals ────────────────────────────
_PARTY_A_SIGNALS = re.compile(
    r"(الفريق\s*الأول|الطرف\s*الأول|البائع|المؤجر|المقاول|المورد|الكفيل|الموكل|المعير)",
    re.UNICODE,
)
_PARTY_B_SIGNALS = re.compile(
    r"(الفريق\s*الثاني|الطرف\s*الثاني|المشتري|المستأجر|صاحب\s*العمل|المتعاقد|المكفول|الوكيل|المستعير)",
    re.UNICODE,
)
_BOTH_PARTIES_SIGNAL = re.compile(
    r"الفريقان|الطرفان|كلا\s*الفريقين",
    re.UNICODE,
)


def _resolve_party_obligation(text: str) -> str:
    """
    When the top-scoring clause type is either party_obligations_a or
    party_obligations_b, use explicit party-mention signals to decide which
    label to assign.

    Resolution order:
      1. If BOTH parties or neither is mentioned → assign to whichever party
         appears first (first match wins).  If neither appears at all, default
         to party_obligations_a.
      2. Party A mentioned (and not B) → party_obligations_a.
      3. Party B mentioned (and not A) → party_obligations_b.
    """
    has_both = bool(_BOTH_PARTIES_SIGNAL.search(text))
    match_a = _PARTY_A_SIGNALS.search(text)
    match_b = _PARTY_B_SIGNALS.search(text)

    if has_both:
        # Symmetric clause — assign to the party that appears first by position
        if match_a and match_b:
            return "party_obligations_a" if match_a.start() <= match_b.start() else "party_obligations_b"
        return "party_obligations_a"   # safe default

    if match_a and not match_b:
        return "party_obligations_a"
    if match_b and not match_a:
        return "party_obligations_b"
    if match_a and match_b:
        # Both present but no symmetric marker — first-mentioned wins
        return "party_obligations_a" if match_a.start() <= match_b.start() else "party_obligations_b"

    # No explicit party mention — default to party_obligations_a
    return "party_obligations_a"


_OBLIGATION_VERBS = re.compile(
    r"(التزم|يلتزم|تعهد|يتعهد|على عاتق|واجب|يجب|مكلف|يحق|أقر|يقر|ضمن|كفل)",
    re.UNICODE,
)


def get_clause_category(text: str, contract_category: str = "") -> tuple[str, float]:
    normalized = normalize_arabic(text)
    leaf_cat = contract_category.split(
        "/")[-1] if "/" in contract_category else contract_category
    bias = CATEGORY_BIAS.get(leaf_cat, {})

    scores = {}
    for ctype, info in CLAUSE_RULES.items():
        score = 0
        for kw in info["keywords"]:
            kw_norm = normalize_arabic(kw)
            if kw_norm in normalized:
                score += 1
        score *= info["weight"]
        score *= bias.get(ctype, 1.0)
        scores[ctype] = score

    best = max(scores, key=scores.get)
    total = sum(scores.values())
    confidence = scores[best] / total if total > 0 else 0.0

    if total == 0 or len(text.strip()) < 50:
        return "general_provisions", 0.5

    # ── Priority override: explicit party signal + obligation verb ─────────
    # When the text explicitly names a party AND contains an obligation verb,
    # we trust the party-signal resolution — UNLESS the scorer already found a
    # more specific financial/penalty type (payment_financial,
    # penalties_damages), which the SRS defines as distinct from obligations.
    _NON_OVERRIDE_TYPES = {"payment_financial", "penalties_damages"}

    has_party_signal = bool(
        _PARTY_A_SIGNALS.search(text)
        or _PARTY_B_SIGNALS.search(text)
        or _BOTH_PARTIES_SIGNAL.search(text)
    )
    has_obligation_verb = bool(_OBLIGATION_VERBS.search(text))

    if has_party_signal and has_obligation_verb and best not in _NON_OVERRIDE_TYPES:
        best = _resolve_party_obligation(text)

    # ── Fallback: scorer picked party_obligations_* without explicit signal ─
    elif best in ("party_obligations_a", "party_obligations_b"):
        best = _resolve_party_obligation(text)

    return best, round(confidence, 3)


def get_risk(text: str) -> tuple[str, str]:
    for level, pattern, reason in RISK_RULES:
        if re.search(pattern, text, re.UNICODE):
            return level, reason

    if len(text.strip()) < 60:
        return "low", "بند قصير - مخاطرة منخفضة"

    return DEFAULT_RISK


def get_category_from_path(filepath: str, base_dir: str) -> str:
    rel = os.path.relpath(filepath, base_dir)
    parts = Path(rel).parts
    if len(parts) > 1:
        return "/".join(parts[:-1])
    return "عام"


def uid(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


# ─────────────────────────────────────────────────────────────────────────────
# 7.  MAIN PIPELINE
# ─────────────────────────────────────────────────────────────────────────────

def make_contract_id(filepath: str, sub_index: int = 0) -> str:
    base = hashlib.sha256(filepath.encode("utf-8")).hexdigest()[:10]
    return f"ctr_{base}_{sub_index}"


def process_dataset(input_dir: str, output_path: str, manifest_path: str = None):
    input_dir = Path(input_dir)
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    manifest_items = {}
    if manifest_path and Path(manifest_path).exists():
        with open(manifest_path, encoding="utf-8") as f:
            manifest = json.load(f)
        for item in manifest.get("items", []):
            manifest_items[item["path"]] = item

    md_files = sorted(input_dir.rglob("*.md"))
    print(f"Found {len(md_files)} contract files")

    records = []
    skipped = 0
    seen_hashes: set[str] = set()
    contract_clauses: dict[str, list[dict]] = {}

    for filepath in md_files:
        try:
            text = filepath.read_text(encoding="utf-8")
        except Exception as e:
            print(f"  ⚠ Could not read {filepath}: {e}")
            continue

        category = get_category_from_path(str(filepath), str(input_dir))
        rel_path = str(Path(filepath).relative_to(input_dir))

        # ── Split multi-contract files ─────────────────────────────────────
        boundary_matches = list(_CONTRACT_BOUNDARY.finditer(text))

        if len(boundary_matches) > 1:
            sub_texts = []
            if boundary_matches[0].start() > 0:
                sub_texts.append(text[: boundary_matches[0].start()])
            for i, bm in enumerate(boundary_matches):
                end = boundary_matches[i + 1].start() if i + \
                    1 < len(boundary_matches) else len(text)
                sub_texts.append(text[bm.start(): end])
        else:
            sub_texts = [text]

        for sub_idx, sub_text in enumerate(sub_texts):
            contract_id = make_contract_id(rel_path, sub_idx)

            # ── Extract articles ───────────────────────────────────────────
            articles = _extract_articles_single(sub_text)

            if not articles:
                paragraphs = [p.strip() for p in sub_text.split(
                    "\n\n") if len(p.strip()) > 60]
                articles = [{"article_num": str(i + 1), "text": p}
                            for i, p in enumerate(paragraphs)]

            clause_position = 0

            for art in articles:
                # ── HYBRID sub-clause splitting ────────────────────────────
                splits = split_subclauses(
                    art["text"].strip(), art["article_num"])

                for sc in splits:
                    art_text = clean_clause_text(sc["text"])

                    if len(art_text) < 50:
                        skipped += 1
                        continue

                    # Exact-content dedup (different article nums, same text → skip)
                    h = uid(art_text)
                    if h in seen_hashes:
                        skipped += 1
                        continue
                    seen_hashes.add(h)

                    clause_position += 1
                    clause_type, confidence = get_clause_category(
                        art_text, category)
                    risk_level, risk_reason = get_risk(art_text)

                    record = {
                        "text": art_text,
                        "clause_type": clause_type,
                        "risk_level": risk_level,
                        "risk_reason": risk_reason,
                        "contract_id": contract_id,
                        "clause_position": clause_position,
                        "total_clauses": 0,           # filled in pass 2
                        # Sub-clause linkage metadata
                        "parent_article_num": sc["parent_article_num"],
                        "sub_clause": sc["sub_clause"],
                    }

                    contract_clauses.setdefault(contract_id, []).append(record)

    # ── Pass 2: fill in total_clauses per contract ─────────────────────────
    for cid, clauses in contract_clauses.items():
        total = len(clauses)
        for rec in clauses:
            rec["total_clauses"] = total
            records.append(rec)

    # ── Write JSONL ────────────────────────────────────────────────────────
    with open(output_path, "w", encoding="utf-8") as f:
        for r in records:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")

    # ── Stats ──────────────────────────────────────────────────────────────
    n_contracts = len(contract_clauses)
    n_subclauses = sum(1 for r in records if r["sub_clause"])
    n_whole = len(records) - n_subclauses
    avg_clauses = len(records) / n_contracts if n_contracts else 0

    print(f"\n{'='*56}")
    print(f"Total contracts              : {n_contracts}")
    print(f"Total records extracted      : {len(records)}")
    print(f"  — whole articles           : {n_whole}")
    print(f"  — sub-clause records       : {n_subclauses}")
    print(f"Avg records/contract         : {avg_clauses:.1f}")
    print(f"Skipped (short/dup)          : {skipped}")
    print(f"Output written to            : {output_path}")
    print()

    type_counts = Counter(r["clause_type"] for r in records)
    risk_counts = Counter(r["risk_level"] for r in records)

    print("Clause type distribution:")
    for k, v in type_counts.most_common():
        pct = 100 * v / len(records)
        print(f"  {k:<30} {v:>5}  ({pct:.1f}%)")

    print("\nRisk level distribution:")
    for k, v in risk_counts.most_common():
        pct = 100 * v / len(records)
        print(f"  {k:<10} {v:>5}  ({pct:.1f}%)")

    return records


# ─────────────────────────────────────────────────────────────────────────────
# 8.  POST-PROCESSING: balance & quality checks
# ─────────────────────────────────────────────────────────────────────────────

def check_balance(records: list[dict], max_pct: float = 0.35):
    type_counts = Counter(r["clause_type"] for r in records)
    total = len(records)
    issues = []
    for t, c in type_counts.items():
        if c / total > max_pct:
            issues.append(
                f"  ⚠ '{t}' is {100*c/total:.1f}% of dataset (threshold: {100*max_pct:.0f}%)")
    if issues:
        print("\nBalance warnings:")
        for i in issues:
            print(i)
    else:
        print("\n✓ Class balance is within acceptable limits")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="AraContract Phase 3 Extractor")
    parser.add_argument("--input", default="scrap/contracts_dataset")
    parser.add_argument("--output", default="arabic_phase3.jsonl")
    parser.add_argument(
        "--manifest", default="scrap/contracts_dataset/manifest.json")
    args = parser.parse_args()

    records = process_dataset(args.input, args.output, args.manifest)
    check_balance(records)
    print("\nDone. Proceed to step5.py to merge with CUAD data.")
