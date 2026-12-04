"""
MeSH Ontology Mapper - v3.1 Layer 3g
Maps ICD-10 diagnosis codes to MeSH descriptors for deterministic PubMed queries.

Uses: mesh_mapping_cache table (seeded by seed_mesh_mappings.py)
Called by: pubmed_service.py, llm_tools.py, app.features.plan_generation

v3.1 bug fixes: attribute mismatches corrected, is_active column added.
"""

import logging
from typing import Optional, List, Dict
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)


class MeshOntologyMapper:
    """Maps ICD-10 codes to MeSH descriptors for evidence retrieval."""

    def __init__(self, db: Session):
        self.db = db

    def get_mesh_terms(self, icd10_code: str) -> List[Dict]:
        """
        Look up MeSH descriptors for an ICD-10 code.
        Falls back: exact -> parent (M54.5->M54).
        """
        from app.models.mesh_mapping_cache import MeshMappingCache

        if not icd10_code or not isinstance(icd10_code, str):
            return []

        icd10_code = icd10_code.strip().upper()

        # Step 1: Exact match
        mappings = (
            self.db.query(MeshMappingCache)
            .filter(MeshMappingCache.icd10_code == icd10_code, MeshMappingCache.is_active == True)
            .all()
        )

        # Step 2: Fallback to parent code
        if not mappings and "." in icd10_code:
            parent = icd10_code.split(".")[0]
            mappings = (
                self.db.query(MeshMappingCache)
                .filter(MeshMappingCache.icd10_code == parent, MeshMappingCache.is_active == True)
                .all()
            )
            if mappings:
                logger.info(
                    f"[MeSH] Fallback {icd10_code} -> parent {parent}: {len(mappings)} mappings"
                )

        # FIX-MESH-CHILD: CIS produces bare codes (I63), seed has I63.9.
        if not mappings and "." not in icd10_code:
            child = icd10_code + ".9"
            mappings = (
                self.db.query(MeshMappingCache)
                .filter(MeshMappingCache.icd10_code == child, MeshMappingCache.is_active == True)
                .all()
            )
            if mappings:
                logger.info(
                    f"[MeSH] Child fallback {icd10_code} -> {child}: {len(mappings)} mappings"
                )
        if not mappings:
            logger.info(f"[MeSH] No mapping for ICD-10: {icd10_code}")
            return []

        result = []
        for m in mappings:
            # FIX: was m.mesh_qualifiers -> now m.include_subheadings
            subheadings = []
            if m.include_subheadings:
                subheadings = [s.strip() for s in m.include_subheadings.split(",") if s.strip()]

            result.append(
                {
                    "mesh_descriptor_id": m.mesh_descriptor_id,
                    "mesh_term": m.mesh_term,
                    "subheadings": subheadings,
                    # FIX: was m.confidence -> now m.mapping_confidence
                    "confidence": m.mapping_confidence,
                    "pubmed_query_term": m.pubmed_query_term,
                    "is_exact_match": m.is_exact_match,
                    "rehab_specialty": m.rehab_specialty,
                }
            )

        _order = {"HIGH": 0, "MODERATE": 1, "LOW": 2}
        result.sort(key=lambda x: _order.get(x.get("confidence", ""), 9))

        logger.info(
            f"[MeSH] {icd10_code} -> {len(result)} mappings, "
            f"best: {result[0]['mesh_term']} ({result[0]['confidence']})"
        )
        return result

    def build_pubmed_query(
        self, icd10_code: str, intervention: str = "rehabilitation"
    ) -> Optional[str]:
        """Build MeSH-qualified PubMed query. Returns None if no mapping."""
        terms = self.get_mesh_terms(icd10_code)
        if not terms:
            return None

        best = terms[0]
        base = best.get("pubmed_query_term", "")
        if not base:
            base = '"' + best["mesh_term"] + '"[MeSH]'

        subheadings = best.get("subheadings", [])
        if intervention.lower() in [s.lower() for s in subheadings]:
            intervention_part = '"' + intervention + '"[Subheading]'
        else:
            intervention_part = '"' + intervention + '"[Title/Abstract]'

        query = base + " AND " + intervention_part
        logger.debug(f"[MeSH] Built query for {icd10_code}: {query}")
        return query

    def build_enhanced_query(
        self,
        icd10_code: str,
        intervention: str = "rehabilitation",
        include_pubtype_filter: bool = True,
        include_humans_filter: bool = True,
        date_min_year: int = None,
        date_max_year: int = None,
    ) -> Optional[str]:
        """Build full MeSH query with pubtype + date filters. Used by pubmed_service.py."""
        base = self.build_pubmed_query(icd10_code, intervention)
        if not base:
            return None

        parts = [base]
        if include_pubtype_filter:
            parts.append(
                "(systematic review[pt] OR randomized controlled trial[pt] OR meta-analysis[pt])"
            )
        if include_humans_filter:
            parts.append("humans[MeSH]")
        if date_min_year and date_max_year:
            parts.append(f"{date_min_year}:{date_max_year}[dp]")

        query = " AND ".join(parts)
        logger.info(f"[MeSH] Enhanced query for {icd10_code}: {query[:120]}...")
        return query

    def get_all_mappings_summary(self) -> Dict:
        """Return summary stats for admin dashboard."""
        from app.models.mesh_mapping_cache import MeshMappingCache

        total = self.db.query(MeshMappingCache).filter(MeshMappingCache.is_active == True).count()
        return {"total_active_mappings": total, "source": "mesh_mapping_cache", "version": "3.1"}
