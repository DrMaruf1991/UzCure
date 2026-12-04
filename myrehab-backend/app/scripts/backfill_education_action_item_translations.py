"""
Backfill `action_item_ru` + `action_item_uz` for legacy patient education cards.

Spec §12A requires every patient-facing field to render in the patient's
language. Migration v971 added `action_item_ru` and `action_item_uz`
columns but left rows created BEFORE that migration with NULL values —
so UZ/RU patients see the English action_item as a fallback.

This script translates the existing English action_item for each
affected card using the LLM router. The script is fully driven by DB
state: it skips cards that already carry RU + UZ translations or that
have no English action_item to translate from. Safe to re-run; the WHERE
clause filters out completed rows.

Usage:
    python -m app.scripts.backfill_education_action_item_translations            # dry-run
    python -m app.scripts.backfill_education_action_item_translations --apply    # commit
    python -m app.scripts.backfill_education_action_item_translations --apply --limit 50
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import re
import sys
from typing import Optional

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from sqlalchemy import or_  # noqa: E402

from app.db.database import SessionLocal  # noqa: E402
from app.models.patient_education_card import PatientEducationCard  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("backfill_action_item_translations")


_TRANSLATE_PROMPT = (
    "Translate the following short patient action instruction into both "
    "Russian (Cyrillic) and Uzbek (Latin script with `oʻ` and `gʻ`). "
    "Keep the tone warm, simple (6th-grade reading level), and preserve "
    "any emoji. Return STRICT JSON only with no commentary or markdown:\n"
    '{{"ru": "<russian>", "uz": "<uzbek>"}}\n\n'
    "English action:\n{action_item}\n"
)


def _extract_json(text: str) -> dict:
    candidate = text.strip()
    fence = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", candidate, re.DOTALL)
    if fence:
        candidate = fence.group(1)
    else:
        start = candidate.find("{")
        end = candidate.rfind("}")
        if start != -1 and end > start:
            candidate = candidate[start : end + 1]
    return json.loads(candidate)


async def _translate(action_item: str) -> Optional[dict]:
    from app.services.llm_router import get_llm_router

    router = get_llm_router()
    try:
        response = await router.generate_subtask(
            _TRANSLATE_PROMPT.format(action_item=action_item),
            max_tokens=400,
            system_instruction=(
                "You translate short patient-facing application text faithfully. "
                "Add or remove nothing. Return strict JSON only."
            ),
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("LLM call failed: %s", type(exc).__name__)
        return None

    try:
        payload = _extract_json(response.text)
    except json.JSONDecodeError:
        logger.warning("LLM returned invalid JSON; skipping card")
        return None

    if not isinstance(payload, dict):
        return None
    ru = payload.get("ru")
    uz = payload.get("uz")
    if not isinstance(ru, str) or not isinstance(uz, str):
        return None
    return {"ru": ru.strip(), "uz": uz.strip()}


async def run(apply: bool, limit: Optional[int]) -> int:
    db = SessionLocal()
    try:
        query = db.query(PatientEducationCard).filter(
            PatientEducationCard.action_item.isnot(None),
            PatientEducationCard.action_item != "",
            or_(
                PatientEducationCard.action_item_ru.is_(None),
                PatientEducationCard.action_item_uz.is_(None),
            ),
        )
        if limit:
            query = query.limit(limit)

        candidates = query.all()
        logger.info("Found %d cards needing translation", len(candidates))
        if not candidates:
            return 0

        if not apply:
            for c in candidates[:5]:
                logger.info(
                    "[dry-run] card id=%d action=%r ru=%s uz=%s",
                    c.id,
                    c.action_item[:80],
                    "OK" if c.action_item_ru else "MISSING",
                    "OK" if c.action_item_uz else "MISSING",
                )
            logger.info(
                "Dry-run: would call LLM for %d cards. Re-run with --apply.", len(candidates)
            )
            return len(candidates)

        translated = 0
        failed = 0
        for card in candidates:
            result = await _translate(card.action_item or "")
            if not result:
                failed += 1
                continue
            if not card.action_item_ru:
                card.action_item_ru = result["ru"]
            if not card.action_item_uz:
                card.action_item_uz = result["uz"]
            db.add(card)
            translated += 1
            if translated % 10 == 0:
                db.commit()
                logger.info("Committed %d cards so far", translated)
        db.commit()
        logger.info("Done. translated=%d failed=%d", translated, failed)
        return translated
    finally:
        db.close()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="Commit changes (default: dry-run).")
    parser.add_argument("--limit", type=int, default=None, help="Process at most this many cards.")
    args = parser.parse_args()
    asyncio.run(run(apply=args.apply, limit=args.limit))
    return 0


if __name__ == "__main__":
    sys.exit(main())
