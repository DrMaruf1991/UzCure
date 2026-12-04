"""A scripted provider for the doctor-edit refresh's two requests (presentation_propagation).

The refresh sends ONE translation request and ONE check, each keyed by a
request-local sentence id ("e0", "e1", ...) whose entry names its targets on the
wire ("en", "ru", "uz", "uz_cyrl"). This double answers both exactly as their
schemas ask, lets a test alter an answer or reject a verdict, and records every
request it was sent.
"""
from __future__ import annotations

import asyncio
import json
import time
from types import SimpleNamespace
from typing import Any, Callable

from app.features.plan_generation.application import plan_presentations as p
from app.features.plan_generation.application.presentation_propagation import WIRE_KEY, propagate
from app.features.plan_generation.infrastructure.fixture_provider import in_script

LANGUAGE = {wire: lang for lang, wire in WIRE_KEY.items()}


def translation_of(text: str, language: str) -> str:
    """'[ru] text' in the locale's script, every number kept."""
    return in_script(f"[{language}] {text}", language)


def targets(request: Any, key: str) -> dict[str, list[str]]:
    """{sentence id: [wire target]} as the request's own schema names them."""
    return {identifier: list(leaf["properties"])
            for identifier, leaf in request.tool_schema["properties"][key]["properties"].items()}


class RefreshDouble:
    def __init__(self, *, alter: Callable[[dict, dict], None] | None = None,
                 judge: Callable[[dict, str, str], bool] | None = None,
                 translate: Callable[[str, str], str] = translation_of,
                 delay: float = 0.0, events: list | None = None):
        self.alter, self.judge, self.translate, self.delay = alter, judge, translate, delay
        self.events = events if events is not None else []
        self.requests: list[Any] = []

    async def __call__(self, request):
        self.requests.append(request)
        payload = json.loads(request.user_message)
        if self.delay:
            await asyncio.sleep(self.delay)
        if request.tool_name == p.TRANSLATE_STAGE:
            answer = {identifier: {wire: self.translate(payload["source"]["entries"][identifier]["text"], LANGUAGE[wire])
                                   for wire in wires}
                      for identifier, wires in targets(request, "translations").items()}
            if self.alter:
                self.alter(answer, payload)
            self.events.append(("translated", time.monotonic()))
            return SimpleNamespace(tool_input={"translations": answer})
        faithful, issues = {}, []
        for identifier, wires in targets(request, "faithful").items():
            faithful[identifier] = {}
            for wire in wires:
                row = payload["source"]["entries"][identifier]
                text = payload["translations"][identifier][wire]
                ok = True if self.judge is None else self.judge(row, LANGUAGE[wire], text)
                faithful[identifier][wire] = ok
                if not ok:
                    issues.append({"id": identifier, "target": wire, "issue": "The meaning differs."})
        self.events.append(("checked", time.monotonic()))
        return SimpleNamespace(tool_input={"faithful": faithful, "issues": issues})

    def stages(self) -> list[str]:
        return [request.tool_name for request in self.requests]

    def translated_paths(self) -> list[str]:
        return [row["path"] for request in self.requests if request.tool_name == p.TRANSLATE_STAGE
                for row in json.loads(request.user_message)["source"]["entries"].values()]

    def checked(self) -> dict[str, dict[str, str]]:
        """{path: {locale: text}} every check request judged."""
        judged: dict[str, dict[str, str]] = {}
        for request in self.requests:
            if request.tool_name != p.VERIFY_STAGE:
                continue
            payload = json.loads(request.user_message)
            for identifier, texts in payload["translations"].items():
                path = payload["source"]["entries"][identifier]["path"]
                judged.setdefault(path, {}).update({LANGUAGE[wire]: text for wire, text in texts.items()})
        return judged


def reuse_from(master: dict, previous: dict | None, previous_master: dict | None = None) -> dict:
    """The verified sentences a refresh reuses, built as refresh_master_presentations builds them."""
    if previous is None:
        return {}
    return {lang: p.reusable_texts(master, p._verified_texts(previous_master or master, previous, lang) or {})
            for lang in p.LANGUAGES[1:]}


def refresh(master: dict, call: Any, *, requested: str = "ru", previous: dict | None = None,
            previous_master: dict | None = None, seconds: float = 200.0, registry_proofs: dict | None = None):
    """(views, English master, provenance, outcome) of one propagation of `master`."""
    outcome = SimpleNamespace(calls=[])
    proofs = registry_proofs
    if proofs is None and previous is not None:
        proofs = {lang: p.registry_proofs(previous, lang) for lang in p.LANGUAGES[1:]}
    views, final, provenance = asyncio.run(propagate(
        master=master, requested=requested, reuse=reuse_from(master, previous, previous_master), call=call,
        record=lambda stage, items, response: SimpleNamespace(operation=stage),
        outcome=outcome, deadline=time.monotonic() + seconds, registry_proofs=proofs))
    return views, final, provenance, outcome


def author_pairs(master: dict, *, language_text: Callable[[str, str], str] = translation_of) -> dict:
    """{English: {locale: text}} as AUTHOR writes them, plus the registry's reviewed
    texts merged over them exactly as the pipeline does before VERIFY."""
    pairs = {english: {lang: language_text(english, lang) for lang in p.LANGUAGES[1:]}
             for english in p._authored_texts(master).values()}
    for english, texts in p.registry_presentation_pairs(master.get("registry_text_bindings") or {}).items():
        pairs.setdefault(english, {}).update(texts)
    return pairs


def confirmed(pairs: dict, *, reject: Callable[[str, str], bool] = lambda english, lang: False) -> dict:
    """VERIFY's multilingual verdict: True for every pair unless `reject` says otherwise."""
    return {english: {lang: not reject(english, lang) for lang in texts} for english, texts in pairs.items()}
