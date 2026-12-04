"""
Deterministic Formulary & Availability Engine (v4)
==================================================

Performs deterministic lookup for drug/device/intervention availability
against country-specific databases. The LLM NEVER judges local
availability — this is a pure database lookup service.

Reference: UzCure_NewsDR.md §1C
"""

import logging
from typing import List

from sqlalchemy.orm import Session
from sqlalchemy.exc import SQLAlchemyError

logger = logging.getLogger(__name__)


class FormularyEngine:
    """
    Deterministic country formulary / availability lookup.
    The LLM never judges local availability — this service does.
    """

    def check_drug_availability(
        self,
        generic_name: str,
        country: str,
        db: Session,
    ) -> dict:
        """
        Check if a drug is available in the given country.
        Returns structured availability data.
        """
        result = {
            "item_name": generic_name,
            "item_type": "drug",
            "available": None,
            "status": None,
            "reimbursed": None,
            "source": None,
            "last_verified": None,
        }

        # 1. Check country-specific formulary
        try:
            from app.models.country_formulary import CountryFormulary

            entry = (
                db.query(CountryFormulary)
                .filter(
                    CountryFormulary.country == country.upper(),
                    CountryFormulary.generic_name.ilike(generic_name),
                )
                .first()
            )

            if entry:
                result["available"] = entry.status in ("available", "hospital_only", "restricted")
                result["status"] = entry.status
                result["reimbursed"] = entry.reimbursed
                result["source"] = "country_formulary"
                result["last_verified"] = (
                    entry.last_verified.isoformat() if entry.last_verified else None
                )
                return result

        except SQLAlchemyError:
            logger.debug("formulary_country_table_not_available")

        # 2. Fallback: WHO Essential Medicines List
        try:
            from app.models.country_formulary import WHOEssentialMedicine

            who_entry = (
                db.query(WHOEssentialMedicine)
                .filter(
                    WHOEssentialMedicine.generic_name.ilike(generic_name),
                )
                .first()
            )

            if who_entry:
                result["available"] = "likely"
                result["status"] = "who_essential"
                result["source"] = "who_eml"
                return result

        except SQLAlchemyError:
            # NOT ImportError. Both models live in app.models.country_formulary;
            # importing them cannot legitimately fail, and catching ImportError here
            # is what let a wrong module path answer "not obtainable in this country"
            # for every device in every market, indistinguishably from an uncurated
            # one. A missing table is an expected deployment state; a missing module
            # is a bug and must not be laundered into a clinical answer.
            logger.debug("formulary_who_table_not_available")

        # 3. Not found in any registry
        result["available"] = "not_confirmed"
        result["status"] = "not_found"
        result["source"] = "lookup_failed"
        return result

    def check_device_availability(
        self,
        device_name: str,
        country: str,
        db: Session,
    ) -> dict:
        """Check device availability in a country."""
        result = {
            "item_name": device_name,
            "item_type": "device",
            "available": "not_confirmed",
            "status": "not_found",
            "source": "lookup_failed",
            "last_verified": None,
        }

        try:
            from app.models.country_formulary import DeviceAvailability

            entry = (
                db.query(DeviceAvailability)
                .filter(
                    DeviceAvailability.country == country.upper(),
                    DeviceAvailability.device_name.ilike(f"%{device_name}%"),
                )
                .first()
            )

            if entry:
                result["available"] = entry.is_available
                result["status"] = entry.regulatory_status
                result["source"] = "device_registry"
                result["last_verified"] = (
                    entry.last_verified.isoformat() if entry.last_verified else None
                )

        except SQLAlchemyError:
            logger.debug("formulary_device_table_not_available")

        return result

    def check_availability_for_article(
        self,
        article: dict,
        country: str,
        db: Session,
    ) -> List[dict]:
        """
        Given an article dict, extract mentioned drugs/devices
        and check their availability. Returns list of availability results.
        """
        results = []

        # Check drugs mentioned in the article
        drug_names = article.get("mentioned_drugs", []) or []
        for drug in drug_names:
            avail = self.check_drug_availability(drug, country, db)
            results.append(avail)

        # Check devices mentioned
        device_names = article.get("mentioned_devices", []) or []
        for device in device_names:
            avail = self.check_device_availability(device, country, db)
            results.append(avail)

        return results
