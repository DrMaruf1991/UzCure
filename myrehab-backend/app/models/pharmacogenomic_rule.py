"""
Pharmacogenomic Rules (Table 39) — Layer 0b: PGx Safety

CPIC-based drug-gene interaction rules. When a patient is prescribed
a drug with known PGx implications, the system alerts the doctor
about potential gene-variant risks even without genetic test data.

Two modes:
  1. KNOWN GENOTYPE:  Patient has genetic test → enforce specific rules
  2. UNKNOWN GENOTYPE: No test → advisory alert to doctor about PGx relevance

Source: Clinical Pharmacogenetics Implementation Consortium (CPIC)
        https://cpicpgx.org/guidelines/
"""

from sqlalchemy import Column, String, Integer, Boolean, Text, ARRAY
from app.db.database import Base


class PharmacogenomicRule(Base):
    __tablename__ = "pharmacogenomic_rules"

    id = Column(Integer, primary_key=True, index=True)

    # --- Gene-Drug Pair ---
    gene = Column(String(30), nullable=False, index=True)  # e.g., CYP2D6, HLA-B, CYP2C19
    gene_variant = Column(String(50), nullable=False)  # e.g., *1502, poor_metabolizer, *2/*3
    drug_atc_code = Column(String(10), nullable=False, index=True)  # e.g., N03AF01 (carbamazepine)
    drug_name = Column(String(100), nullable=False)  # Human-readable

    # --- Clinical Impact ---
    risk_level = Column(String(20), nullable=False)  # HIGH, MODERATE, LOW
    interaction_type = Column(
        String(30), nullable=False
    )  # TOXICITY, REDUCED_EFFICACY, ALTERED_METABOLISM
    clinical_consequence = Column(Text, nullable=False)  # e.g., "SJS/TEN risk 5-8% in carriers"

    # --- Recommendations ---
    recommendation_if_known = Column(Text, nullable=False)  # If genotype IS known
    recommendation_if_unknown = Column(Text, nullable=False)  # Advisory when no genetic data
    exercise_impact = Column(Text, nullable=True)  # How this affects rehab exercise plan

    # --- Dosing ---
    dose_adjustment = Column(
        String(100), nullable=True
    )  # e.g., "Reduce 50%", "Contraindicated", "Standard"
    alternative_drugs = Column(ARRAY(String), nullable=True)  # e.g., ["lamotrigine", "valproate"]

    # --- Evidence ---
    cpic_guideline_id = Column(String(50), nullable=True)  # e.g., "CPIC-2024-CYP2D6-codeine"
    evidence_source = Column(Text, nullable=False)
    evidence_tier = Column(Integer, default=1)  # 1=CPIC Level A, 2=Level B, 3=Level C

    # --- Metadata ---
    populations_at_risk = Column(
        ARRAY(String), nullable=True
    )  # e.g., ["Southeast Asian", "Han Chinese"]
    is_active = Column(Boolean, default=True)

    def to_dict(self):
        return {
            "gene": self.gene,
            "gene_variant": self.gene_variant,
            "drug_atc_code": self.drug_atc_code,
            "drug_name": self.drug_name,
            "risk_level": self.risk_level,
            "interaction_type": self.interaction_type,
            "clinical_consequence": self.clinical_consequence,
            "recommendation_if_known": self.recommendation_if_known,
            "recommendation_if_unknown": self.recommendation_if_unknown,
            "exercise_impact": self.exercise_impact,
            "dose_adjustment": self.dose_adjustment,
            "alternative_drugs": self.alternative_drugs,
            "cpic_guideline_id": self.cpic_guideline_id,
            "evidence_source": self.evidence_source,
            "populations_at_risk": self.populations_at_risk,
        }
