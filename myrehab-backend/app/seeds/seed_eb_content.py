"""Retire unchanged legacy clinical seed rows; never install static advice.

Fingerprints identify only the exact 27 former built-in content revisions.
Rows modified by a clinic (including translations/evidence/version) survive.
No rows are deleted, and patient-specific retrieved plan content is separate.
"""
import hashlib
import json
from sqlalchemy.orm import Session

CONTENT_IDENTITY_FIELDS = ('content_type', 'condition_category', 'title_en', 'title_ru', 'title_uz', 'body_en', 'body_ru', 'body_uz', 'evidence_source', 'evidence_level', 'pmid', 'sort_order', 'version')
RETIRED_BUILTIN_FINGERPRINTS = frozenset({
    "45f6784476c270ea57ae15ac3e4b57214d8ac4b421ea6824670e507c9affc497",
    "ef97ac3d9974d27057bdb437dfe7112ca909517c23b3c5d12c508bd9ce991e87",
    "080caee1b889c232d0c61a83b46bfd6d3ee4abbaae9990fd37086d8beb1c78a1",
    "ff37ff95b6837e14a8eef2279cc8da55f765c7a2f051d25c85a6bd842e35b941",
    "9731f302b2beb6b650b8d60e113afd77f540c1516014cf153c764820205bc2cf",
    "124e03e9d01993fb69833d07c710c77850c766f9eb442b3a42c8835006e61ff4",
    "827b34a2960072969308413ed63f1d82e00ce00beef3f03e7f6a4e0696510e03",
    "9e7612aa2e6a099295826f443f5e335f1baa55dbbbe41da3ff01339733782d68",
    "a1573edb03dc09b08a598e7560882bdacc2ea6c52f3bc27287e78bb26279b209",
    "c3c160f607f414d2441365c69ad1832f57286584102c691abf54378c92b3e774",
    "d772d90500a11ca3c2370d112ec035918e8ace5a49c1905a7008e9711471fa6a",
    "dae4ca3eb8165afd8bf5c925ec93142ad32cdcbd99ebf86888af334e7b689fef",
    "20037cda03782b6b8aec678da1a829d65141cfac67dbcc789953beb2180d93ea",
    "f73537607c6ca7d5c19028ecc3d30150604d5247eb7deb67002ff7e7410f9acc",
    "68fdab5e57003de9ae27189df39d801b4aefa98d9aef5906566b61eedc320daa",
    "db67d5f5e3df05460250acdf9dd40d1608ed0448b534bc9638481feb47386f29",
    "56afc0bea9848194042d782959e3bac312ea230ab551aec67323f9bc74e294ce",
    "e32859a725d91e20b3ac4596614a42b70c6ed45303136d1c8e47a404d1694928",
    "4d940e6fbaa57a783c22b80b88f98356a8d048dd16bffaa94147ea005f9d59be",
    "efffd4a98a7a0fba483ba7d1da0e10fb068d3cd3677396fdabb8056257bbe1b1",
    "991522fb6f396c548f5cbda26e2c67c5b5ffd24147e082422243445c10c0d4be",
    "3922a17f847aa8710b6aa3a379528a439985c732a71434a579cf48c597b78f58",
    "360d2d253229850144d16043360fbcb7d3f467372cb73fe68e20645f2cf94f36",
    "e9606a447df8272b1d6cdc75e56dda333bd05588c3dd65b639dd4bf297d75c70",
    "05d4acbffa9dd15e14e8f34d06fda861455ab7c2e47e26840b5b7acb0a5ad10c",
    "168fe6d07dc2b2399c8c4365110c31478d9af363772c7692df7d1e7d3466702d",
    "9f7bf6fbf80d9a8c440d835d38a628327d30cc66bacfa29af4a45af4b5969e9d",
})


def content_fingerprint(row) -> str:
    values = {key: getattr(row, key) for key in CONTENT_IDENTITY_FIELDS}
    return hashlib.sha256(json.dumps(values, sort_keys=True, ensure_ascii=False,
        separators=(",", ":")).encode()).hexdigest()


def seed_eb_content(db: Session) -> dict:
    """Compatibility bootstrap entry point: deactivate exact legacy seeds only."""
    from app.models.eb_notification import EBContent
    if db.get_bind().dialect.name == "postgresql":
        from sqlalchemy import text
        db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:namespace, 0))"),
            {"namespace":"uzcure.bootstrap.eb_content"})
    deactivated = 0
    for row in db.query(EBContent).filter(EBContent.is_active.is_(True)).yield_per(500):
        if content_fingerprint(row) in RETIRED_BUILTIN_FINGERPRINTS:
            row.is_active = False
            deactivated += 1
    db.commit()
    return {"status":"legacy_static_advice_retired", "inserted":0, "deactivated":deactivated}


if __name__ == "__main__":
    import json
    from app.db.database import SessionLocal
    with SessionLocal() as db:
        print(json.dumps(seed_eb_content(db)))
