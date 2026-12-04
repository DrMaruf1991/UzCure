"""
Appraisal Enrichment Layer (v4) — Upstream Structured Scoring
=============================================================

Extracts deterministic appraisal signals from PubMed metadata,
MeSH terms, ClinicalTrials.gov registry data, and abstract structure.

NO LLM involved. Pure deterministic parsing.

The LLM receives these pre-scored fields — it NEVER infers evidence
quality from abstract prose alone.

Reference: UzCure_NewsDR.md §1A
"""

import re
import logging
from typing import Optional

from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)


# ── Oxford CEBM Level Mapping (deterministic) ──────────────────────────

CEBM_LEVEL_MAP = {
    "SR_MA": "1a",
    "RCT": "1b",
    "cohort_prospective": "2b",
    "cohort_retrospective": "2b",
    "case_control": "3b",
    "cross_sectional": "3b",
    "case_series": "4",
    "case_report": "4",
    "expert_opinion": "5",
    "narrative_review": "5",
    "practice_guideline": "varies",
    "unknown": "not_classified",
}


# ── Regex patterns for abstract parsing ─────────────────────────────────

SAMPLE_SIZE_PATTERNS = [
    re.compile(r"[Nn]\s*=\s*(\d[\d,]*)", re.IGNORECASE),
    re.compile(
        r"(\d[\d,]*)\s+(?:patients|participants|subjects|individuals|adults|children)",
        re.IGNORECASE,
    ),
    re.compile(r"enrolled\s+(\d[\d,]*)", re.IGNORECASE),
    re.compile(r"sample\s+(?:size\s+)?(?:of\s+)?(\d[\d,]*)", re.IGNORECASE),
    re.compile(
        r"(\d[\d,]*)\s+(?:were\s+)?(?:randomly\s+)?(?:allocated|randomized|assigned)", re.IGNORECASE
    ),
]

FOLLOW_UP_PATTERNS = [
    re.compile(
        r"(?:followed|follow-up|follow\s+up)\s+(?:for\s+)?(\d+(?:\.\d+)?)\s*(month|year|week)s?",
        re.IGNORECASE,
    ),
    re.compile(
        r"(\d+(?:\.\d+)?)\s*-?\s*(month|year|week)s?\s+(?:follow-up|follow\s+up)", re.IGNORECASE
    ),
    re.compile(r"(?:at|over)\s+(\d+(?:\.\d+)?)\s*(month|year|week)s?", re.IGNORECASE),
]

NCT_PATTERN = re.compile(r"NCT\d{8}")


class AppraisalEnrichment:
    """
    Attaches deterministic appraisal_signals{} to every verified article
    BEFORE it reaches the LLM. No LLM involvement.
    """

    def enrich_article(self, article: dict, db: Session) -> dict:
        """
        Attaches appraisal_signals{} to every verified article
        BEFORE it reaches the LLM.
        """
        signals = {}

        pub_types = article.get("publication_type", []) or []
        mesh = article.get("mesh_terms", []) or []
        abstract = article.get("abstract_text", "") or ""

        # 1. Study design classification
        signals["study_design"] = classify_study_design(pub_types, mesh)

        # 2. Sample size extraction (regex-based)
        signals["sample_size"] = extract_sample_size(abstract)

        # 3. Blinding status (from MeSH)
        signals["blinding"] = _classify_blinding(mesh)

        # 4. Multi-center flag
        signals["multicenter"] = _check_multicenter(pub_types, abstract)

        # 5. Trial registration status
        nct_id = extract_nct_id(abstract)
        if nct_id:
            signals["registered"] = True
            signals["registration_id"] = nct_id
            signals["outcome_switching_flag"] = False  # default; updated if CTgov queried
        else:
            signals["registered"] = None
            signals["registration_id"] = None
            signals["outcome_switching_flag"] = None

        # 6. Follow-up duration
        signals["follow_up_months"] = extract_follow_up_duration(abstract)

        # 7. Primary endpoint type
        signals["endpoint_type"] = classify_endpoint(abstract)

        # 8. Funding / COI flag
        signals["funding_source"] = extract_funding(abstract, article.get("raw_json", {}))
        signals["coi_flag"] = signals["funding_source"] == "industry"

        # 9. ROB proxy (for RCTs only)
        if signals["study_design"] == "RCT":
            signals["rob_proxy"] = compute_rob_proxy(signals)
        else:
            signals["rob_proxy"] = None

        # 10. AMSTAR 2 proxy (for SR/MA only)
        if signals["study_design"] == "SR_MA":
            signals["amstar2_proxy"] = compute_amstar2_proxy(abstract, article)
        else:
            signals["amstar2_proxy"] = None

        # 11. AGREE II proxy (for guidelines only)
        if signals["study_design"] == "practice_guideline":
            issuing_body = article.get("issuing_body", "")
            signals["agree2_proxy"] = compute_agree2_proxy(issuing_body, article, db)
        else:
            signals["agree2_proxy"] = None

        # 12. Oxford CEBM level (deterministic)
        signals["evidence_level_cebm"] = classify_cebm_level(signals["study_design"])

        # 13. Harms reporting quality
        signals["harms_reported"] = any(
            term in abstract.lower()
            for term in [
                "adverse",
                "side effect",
                "safety",
                "harm",
                "toxicity",
                "serious adverse event",
                "discontinuation",
            ]
        )

        article["appraisal_signals"] = signals
        return article


# ── Classification Functions ─────────────────────────────────────────────


def classify_study_design(pub_types: list, mesh: list) -> str:
    """
    Deterministic study design classification from PubMed metadata.
    Uses publication_type and MeSH terms — no LLM guessing.
    """
    pub_types_lower = [pt.lower() for pt in pub_types]
    mesh_lower = [m.lower() for m in mesh]

    if any("meta-analysis" in pt for pt in pub_types_lower):
        return "SR_MA"
    if any("systematic review" in pt for pt in pub_types_lower):
        return "SR_MA"
    if any("meta-analysis" in m for m in mesh_lower):
        return "SR_MA"
    if any("practice guideline" in pt for pt in pub_types_lower):
        return "practice_guideline"
    if any("guideline" in pt for pt in pub_types_lower):
        return "practice_guideline"
    if any("randomized controlled trial" in pt for pt in pub_types_lower):
        return "RCT"
    if any("clinical trial" in pt for pt in pub_types_lower):
        return "RCT"
    if any("cohort studies" in m for m in mesh_lower):
        if any("prospective" in m for m in mesh_lower):
            return "cohort_prospective"
        return "cohort_retrospective"
    if any("case-control studies" in m for m in mesh_lower):
        return "case_control"
    if any("cross-sectional studies" in m for m in mesh_lower):
        return "cross_sectional"
    if any("case reports" in pt for pt in pub_types_lower):
        return "case_report"
    if any("review" in pt for pt in pub_types_lower):
        return "narrative_review"

    return "unknown"


def extract_sample_size(abstract: str) -> Optional[int]:
    """Extract sample size from abstract using regex patterns."""
    if not abstract:
        return None

    for pattern in SAMPLE_SIZE_PATTERNS:
        match = pattern.search(abstract)
        if match:
            try:
                return int(match.group(1).replace(",", ""))
            except (ValueError, IndexError):
                continue
    return None


def extract_nct_id(abstract: str) -> Optional[str]:
    """Extract ClinicalTrials.gov ID from abstract text."""
    if not abstract:
        return None
    match = NCT_PATTERN.search(abstract)
    return match.group(0) if match else None


def extract_follow_up_duration(abstract: str) -> Optional[float]:
    """Extract follow-up duration in months from abstract."""
    if not abstract:
        return None

    for pattern in FOLLOW_UP_PATTERNS:
        match = pattern.search(abstract)
        if match:
            try:
                value = float(match.group(1))
                unit = match.group(2).lower()
                if "year" in unit:
                    return value * 12
                if "week" in unit:
                    return value / 4.33
                return value  # months
            except (ValueError, IndexError):
                continue
    return None


def classify_endpoint(abstract: str) -> str:
    """Classify primary endpoint type from abstract text."""
    if not abstract:
        return "not_identified"
    lower = abstract.lower()

    if any(t in lower for t in ["mortality", "death", "survival"]):
        return "mortality"
    if any(
        t in lower
        for t in [
            "clinical event",
            "hospitalization",
            "readmission",
            "stroke",
            "myocardial infarction",
        ]
    ):
        return "clinical_event"
    if any(
        t in lower for t in ["patient-reported", "quality of life", "qol", "vas ", "sf-36", "eq-5d"]
    ):
        return "patient_reported"
    if any(t in lower for t in ["composite endpoint", "composite outcome"]):
        return "composite"
    if any(
        t in lower
        for t in ["biomarker", "surrogate", "hemoglobin", "hba1c", "crp ", "blood pressure"]
    ):
        return "surrogate"

    return "not_identified"


def extract_funding(abstract: str, raw_json: dict) -> str:
    """Extract funding source from abstract and metadata."""
    lower = (abstract or "").lower()
    grants = str(raw_json.get("grant_info", "")).lower() if raw_json else ""
    combined = lower + " " + grants

    industry_markers = [
        "pfizer",
        "novartis",
        "roche",
        "astrazeneca",
        "merck",
        "bayer",
        "sanofi",
        "gsk",
        "johnson",
        "abbvie",
        "amgen",
        "industry",
        "pharmaceutical",
        "pharma",
        "sponsored by",
    ]
    public_markers = [
        "nih",
        "nsf",
        "national institutes",
        "government",
        "public",
        "national science",
        "medical research council",
        "wellcome trust",
    ]

    has_industry = any(m in combined for m in industry_markers)
    has_public = any(m in combined for m in public_markers)

    if has_industry and has_public:
        return "mixed"
    if has_industry:
        return "industry"
    if has_public:
        return "public"
    return "not_reported"


def compute_rob_proxy(signals: dict) -> str:
    """
    Risk-of-bias proxy for RCTs. Based on extractable signals.
    NOT a full ROB 2 assessment — structured proxy.
    """
    risk_score = 0
    total_domains = 0

    # Domain 1: Blinding
    total_domains += 1
    blinding = signals.get("blinding", "not_reported")
    if blinding == "double_blind":
        risk_score += 0
    elif blinding == "single_blind":
        risk_score += 1
    elif blinding == "open_label":
        risk_score += 2
    else:
        risk_score += 1

    # Domain 2: Pre-registration
    total_domains += 1
    registered = signals.get("registered")
    if registered is True and not signals.get("outcome_switching_flag"):
        risk_score += 0
    elif registered is True and signals.get("outcome_switching_flag"):
        risk_score += 2
    elif registered is None:
        risk_score += 1
    else:
        risk_score += 1

    # Domain 3: Sample size
    total_domains += 1
    n = signals.get("sample_size")
    if n and n >= 200:
        risk_score += 0
    elif n and n >= 50:
        risk_score += 1
    elif n and n < 50:
        risk_score += 2
    else:
        risk_score += 1

    # Domain 4: Follow-up
    total_domains += 1
    fu = signals.get("follow_up_months")
    if fu and fu >= 12:
        risk_score += 0
    elif fu and fu >= 3:
        risk_score += 1
    elif fu and fu < 3:
        risk_score += 2
    else:
        risk_score += 1

    # Domain 5: Multi-center
    total_domains += 1
    if signals.get("multicenter"):
        risk_score += 0
    else:
        risk_score += 1

    avg = risk_score / total_domains if total_domains > 0 else 1
    if avg < 0.5:
        return "low_risk"
    elif avg < 1.5:
        return "some_concerns"
    else:
        return "high_risk"


def compute_amstar2_proxy(abstract: str, article: dict) -> str:
    """
    AMSTAR 2 proxy for systematic reviews/meta-analyses.
    Checks key quality markers from abstract text.
    """
    if not abstract:
        return "cannot_assess"
    lower = abstract.lower()
    score = 0
    total = 5

    # 1. Protocol registration (PROSPERO)
    if "prospero" in lower or "protocol registered" in lower:
        score += 1

    # 2. Comprehensive search (multiple databases)
    db_markers = ["medline", "pubmed", "embase", "cochrane", "cinahl", "web of science"]
    db_count = sum(1 for m in db_markers if m in lower)
    if db_count >= 2:
        score += 1

    # 3. Risk of bias assessment
    if any(
        t in lower
        for t in [
            "risk of bias",
            "quality assessment",
            "methodological quality",
            "newcastle-ottawa",
            "cochrane risk",
        ]
    ):
        score += 1

    # 4. Quantitative synthesis
    if any(
        t in lower
        for t in ["meta-analysis", "pooled", "heterogeneity", "i²", "i-squared", "forest plot"]
    ):
        score += 1

    # 5. Publication bias
    if any(t in lower for t in ["publication bias", "funnel plot", "egger", "trim and fill"]):
        score += 1

    ratio = score / total
    if ratio >= 0.8:
        return "high"
    elif ratio >= 0.6:
        return "moderate"
    elif ratio >= 0.4:
        return "low"
    else:
        return "critically_low"


def compute_agree2_proxy(issuing_body: str, article: dict, db: Session) -> str:
    """
    AGREE II proxy for clinical practice guidelines.
    Checks if issuing body is authoritative and if key quality markers present.
    """
    score = 0
    total = 5

    # 1. Is issuing body in our authoritative society registry?
    if issuing_body:
        try:
            from app.models.evidence_society import EvidenceSociety

            known = (
                db.query(EvidenceSociety)
                .filter(EvidenceSociety.abbreviation == issuing_body)
                .first()
            )
            if known:
                score += 1
        except Exception:
            # Table may not exist yet; treat as unknown
            if len(issuing_body) >= 2:
                score += 1  # non-empty issuing body = some credit

    # 2. Does it declare evidence grading system?
    abstract = (article.get("abstract_text", "") or "").lower()
    if any(t in abstract for t in ["grade", "oxford", "sign", "nice", "evidence quality"]):
        score += 1

    # 3. Recommendation strength declared?
    if any(
        t in abstract
        for t in [
            "strong recommendation",
            "conditional recommendation",
            "weak recommendation",
            "level of recommendation",
        ]
    ):
        score += 1

    # 4. Systematic review of evidence?
    if any(
        t in abstract for t in ["systematic review", "systematic search", "comprehensive search"]
    ):
        score += 1

    # 5. Stakeholder involvement or update procedure?
    if any(
        t in abstract
        for t in ["stakeholder", "multidisciplinary", "consensus", "panel", "update", "revision"]
    ):
        score += 1

    ratio = score / total
    if ratio >= 0.8:
        return "high"
    elif ratio >= 0.6:
        return "moderate"
    elif ratio >= 0.4:
        return "low"
    else:
        return "cannot_assess"


def classify_cebm_level(study_design: str) -> str:
    """Deterministic Oxford CEBM evidence level from study design."""
    return CEBM_LEVEL_MAP.get(study_design, "not_classified")


# ── Private helpers ──────────────────────────────────────────────────────


def _classify_blinding(mesh: list) -> str:
    mesh_lower = [m.lower() for m in mesh]
    if "double-blind method" in mesh_lower or "double blind method" in mesh_lower:
        return "double_blind"
    if "single-blind method" in mesh_lower or "single blind method" in mesh_lower:
        return "single_blind"
    if any(t in mesh_lower for t in ["open label", "non-randomized"]):
        return "open_label"
    return "not_reported"


def _check_multicenter(pub_types: list, abstract: str) -> bool:
    if "Multicenter Study" in pub_types:
        return True
    lower = (abstract or "").lower()
    return "multicenter" in lower or "multicentre" in lower or "multi-center" in lower
