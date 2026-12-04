"""
Regulatory Compliance Mapper - v3.0 Layer 12
Maps UzCure pipeline outputs to regulatory framework requirements.
Tracks compliance with:
  - FDA CDS Guidance 2026 (Clinical Decision Support)
  - EU MDR 2017/745 (Medical Device Regulation)
  - Uzbekistan MoH digital health requirements

Note: UzCure is classified as a CDS tool, NOT a medical device.
This mapper documents that classification and tracks compliance evidence.
"""

import logging
from datetime import datetime
from typing import Dict

logger = logging.getLogger(__name__)

# Regulatory framework definitions
FRAMEWORKS = {
    "FDA_CDS_2026": {
        "name": "FDA Clinical Decision Support Guidance 2026",
        "classification": "Non-device CDS",
        "criteria": [
            "not_intended_to_replace_clinical_judgment",
            "clinician_in_the_loop",
            "transparent_evidence_basis",
            "patient_specific_recommendations",
        ],
        "uzcure_compliance": {
            "not_intended_to_replace_clinical_judgment": True,
            "clinician_in_the_loop": True,  # Doctor approval required
            "transparent_evidence_basis": True,  # Evidence ledger
            "patient_specific_recommendations": True,  # Case-based generation
        },
    },
    "EU_MDR_2017_745": {
        "name": "EU Medical Device Regulation 2017/745",
        "classification": "Not classified as medical device (CDS exemption)",
        "criteria": [
            "intended_purpose_documented",
            "risk_classification_assessed",
            "clinical_evaluation_performed",
        ],
        "uzcure_compliance": {
            "intended_purpose_documented": True,
            "risk_classification_assessed": True,  # Class I / non-device
            "clinical_evaluation_performed": False,  # Pending
        },
    },
    "UZ_MOH_DIGITAL": {
        "name": "Uzbekistan MoH Digital Health Framework",
        "classification": "Clinical Decision Support System",
        "criteria": [
            "data_localization_compliant",
            "medical_professional_oversight",
            "patient_consent_tracked",
        ],
        "uzcure_compliance": {
            "data_localization_compliant": True,  # self-hosted deployment
            "medical_professional_oversight": True,  # Doctor approval
            "patient_consent_tracked": True,  # consent_records table
        },
    },
}


class RegulatoryComplianceMapper:
    """Maps pipeline outputs to regulatory compliance requirements."""

    def __init__(self):
        self.frameworks = FRAMEWORKS

    def get_compliance_status(self, framework_id: str = None) -> Dict:
        """
        Get current compliance status for specified framework or all.
        Returns compliance map with pass/fail for each criterion.
        """
        if framework_id and framework_id in self.frameworks:
            return self._assess_framework(framework_id)

        return {fid: self._assess_framework(fid) for fid in self.frameworks}

    def _assess_framework(self, framework_id: str) -> Dict:
        """Assess compliance for a single framework."""
        fw = self.frameworks[framework_id]
        compliance = fw.get("uzcure_compliance", {})

        total = len(compliance)
        passed = sum(1 for v in compliance.values() if v)

        return {
            "framework": fw["name"],
            "classification": fw["classification"],
            "total_criteria": total,
            "criteria_met": passed,
            "compliant": passed == total,
            "details": compliance,
            "assessed_at": datetime.now().isoformat(),
        }

    def generate_compliance_report(self) -> str:
        """Generate a text compliance report for all frameworks."""
        lines = [
            "UZCURE REGULATORY COMPLIANCE REPORT",
            f"Generated: {datetime.now().isoformat()}",
            "=" * 50,
        ]

        all_status = self.get_compliance_status()
        for fid, status in all_status.items():
            lines.append(f"\n{status['framework']}")
            lines.append(f"  Classification: {status['classification']}")
            compliant_str = "COMPLIANT" if status["compliant"] else "NON-COMPLIANT"
            lines.append(
                f"  Status: {compliant_str} ({status['criteria_met']}/{status['total_criteria']})"
            )

            for criterion, met in status["details"].items():
                marker = "[OK]" if met else "[!!]"
                lines.append(f"    {marker} {criterion}")

        return "\n".join(lines)

    def get_plan_regulatory_metadata(self, plan_data: Dict) -> Dict:
        """
        Generate regulatory metadata to attach to a rehabilitation plan.
        This metadata documents the CDS classification for each plan.
        """
        return {
            "cds_classification": "non_device_cds",
            "clinician_review_required": True,
            "evidence_transparency": "evidence_ledger_linked",
            "regulatory_frameworks": ["FDA_CDS_2026", "UZ_MOH_DIGITAL"],
            "generated_at": datetime.now().isoformat(),
            "disclaimer": (
                "This rehabilitation plan is generated by a Clinical Decision Support system. "
                "It requires review and approval by a qualified healthcare professional "
                "before being provided to the patient."
            ),
        }
