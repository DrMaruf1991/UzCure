"""Provider calls, text utilities, privacy scrub, external evidence sources, JSON-schema helpers.

Call `configure(settings)` once at start-up. Every provider call is costed with the configured price table and added
to the job's step record; with V4_BUDGET_USD > 0 a cumulative ledger refuses calls past the cap.
"""
from __future__ import annotations

import hashlib
import json
import os
from copy import deepcopy
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

from .config import Settings

LANGS = ["en", "ru", "uz-Latn", "uz-Cyrl"]
_S: Settings | None = None
_lock = threading.Lock()


def configure(settings: Settings) -> None:
    global _S
    _S = settings
    Path(settings.data_dir).mkdir(parents=True, exist_ok=True)


def settings() -> Settings:
    if _S is None:
        configure(Settings())
    return _S  # type: ignore[return-value]


# ================================================================ spend ledger (optional cap)
def _ledger() -> Path:
    return Path(settings().data_dir) / "spend.json"


def spent() -> float:
    try:
        return float(json.loads(_ledger().read_text())["usd"])
    except Exception:  # noqa: BLE001
        return 0.0


def add_spend(usd: float) -> None:
    with _lock:
        _ledger().write_text(json.dumps({"usd": round(spent() + usd, 6)}))


def cost_of(model: str, usage: dict) -> float:
    pin, pout, pcache = settings().prices.get(model, (0, 0, 0))
    inp = usage.get("input_tokens", 0) or 0
    cached = (usage.get("input_tokens_details") or {}).get("cached_tokens", 0) or 0
    out = usage.get("output_tokens", 0) or 0
    return ((inp - cached) * pin + cached * pcache + out * pout) / 1e6


# ================================================================ HTTP + provider
class BudgetExceeded(RuntimeError):
    code, retryable = "BUDGET_REACHED", False


class DeadlineExceeded(RuntimeError):
    code, retryable = "DEADLINE", True


class ProviderError(RuntimeError):
    """A provider failure with a stable code and whether the platform may retry the whole job."""

    def __init__(self, code: str, message: str, retryable: bool) -> None:
        super().__init__(f"{code}: {message}")
        self.code, self.retryable = code, retryable


def remaining(deadline: float | None) -> float:
    return float("inf") if deadline is None else deadline - time.monotonic()


_ncbi_lock = threading.Lock()
_ncbi_last = [0.0]


def _ncbi_throttle() -> None:
    """NCBI E-utilities allow 3 requests/s per IP without a key, 10/s with one — shared by every job in the process."""
    gap = 0.1 if settings().ncbi_api_key else 0.34
    with _ncbi_lock:
        wait = _ncbi_last[0] + gap - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        _ncbi_last[0] = time.monotonic()


def _http(url: str, body: dict | None = None, timeout: float = 60, headers: dict | None = None) -> bytes:
    if "eutils.ncbi.nlm.nih.gov" in url:
        _ncbi_throttle()
        if settings().ncbi_api_key and "api_key=" not in url:
            url += ("&" if "?" in url else "?") + "api_key=" + urllib.parse.quote(settings().ncbi_api_key)
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method="POST" if body is not None else "GET",
                                 headers={"User-Agent": "uzcure-v4/1.0", **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def _quota(text: str) -> bool:
    """The provider says the account has no credit (not a passing rate limit)."""
    return bool(re.search(r"insufficient_quota|credit_balance_exhausted|billing_hard_limit", text or ""))


class StreamStalled(TimeoutError):
    """A streamed answer sent nothing for the idle limit, or ran past the stage cap."""


def _http_stream(url: str, body: dict, idle_s: float, total_s: float, headers: dict) -> dict:
    """POST a Responses request with stream=true and return the final response object (the `response` of the
    response.completed / response.incomplete event). The socket timeout is the IDLE limit: a provider that stops
    sending is noticed after idle_s, not after the whole stage cap. A failed/error event raises an HTTP-like fault."""
    data = json.dumps({**body, "stream": True}).encode()
    req = urllib.request.Request(url, data=data, method="POST",
                                 headers={"User-Agent": "uzcure-v4/1.0", "Accept": "text/event-stream", **headers})
    end = time.monotonic() + total_s
    with urllib.request.urlopen(req, timeout=idle_s) as r:
        event, buf = None, []
        while True:
            if time.monotonic() > end:
                raise StreamStalled("stream ran past the stage cap")
            raw = r.readline()
            if not raw:
                break
            line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
            if line.startswith("event:"):
                event = line[6:].strip()
            elif line.startswith("data:"):
                buf.append(line[5:].lstrip())
            elif not line and buf:
                payload, buf = "\n".join(buf), []
                if payload == "[DONE]":
                    break
                try:
                    ev = json.loads(payload)
                except json.JSONDecodeError:
                    continue
                kind = ev.get("type") or event
                if kind in ("response.completed", "response.incomplete"):
                    return ev.get("response") or {}
                if kind in ("response.failed", "error"):
                    err = (ev.get("response") or {}).get("error") or ev.get("error") or {}
                    if _quota(json.dumps(err)):
                        raise ProviderError("PROVIDER_QUOTA", "provider account has no credits left", False)
                    # retried like an HTTP 5xx of the plain request (three tries), not failed at once
                    raise ConnectionError(f"stream {kind}: {str(err)[:200]}")
    raise StreamStalled("stream ended without a final response")


_call_slots: threading.BoundedSemaphore | None = None
_call_slots_size = 0
_call_slots_lock = threading.Lock()


def _slots() -> threading.BoundedSemaphore:
    """The process-wide limit on provider calls in flight (V4_MAX_PARALLEL_CALLS)."""
    global _call_slots, _call_slots_size
    want = max(1, int(getattr(settings(), "max_parallel_calls", 32) or 32))
    with _call_slots_lock:
        if _call_slots is None or _call_slots_size != want:
            _call_slots, _call_slots_size = threading.BoundedSemaphore(want), want
        return _call_slots


def _openai(path: str, body: dict, deadline: float | None = None, timeout_s: float | None = None) -> dict:
    """One provider call through the process-wide slot limit: waits for a slot, never past the job deadline."""
    slots = _slots()
    wait = remaining(deadline) - 5
    if not slots.acquire(timeout=None if wait == float("inf") else max(0.0, wait)):
        raise DeadlineExceeded(f"job deadline reached while waiting for a provider slot ({path})")
    try:
        return _openai_call(path, body, deadline, timeout_s)
    finally:
        slots.release()


# RATE LIMITS UNDER LOAD (many doctors at once): a 429/503 is waited out with growing, jittered pauses until the job's
# own deadline - never a fixed three tries (38 s), which failed a plan for a short burst of the provider's limit.
RATE_LIMIT_CODES = (429, 503)
MAX_PROVIDER_ATTEMPTS = 200  # rate limits are bounded by the job deadline, not by a small count


BACKOFF_SCALE = 1.0  # tests shrink the pauses; production keeps real seconds


def _backoff(attempt: int) -> float:
    import random
    return min(30.0, 3.0 * (2 ** attempt)) * random.uniform(1.0, 1.3) * BACKOFF_SCALE


def _openai_call(path: str, body: dict, deadline: float | None = None, timeout_s: float | None = None) -> dict:
    """Owner NEVER-FAIL: transient faults wait and continue, but never past the job deadline (360 s guardrail)."""
    s = settings()
    if not s.openai_api_key:
        raise ProviderError("PROVIDER_AUTH", "OPENAI_API_KEY is not configured", False)
    backoff = (3, 10, 25)
    for attempt in range(MAX_PROVIDER_ATTEMPTS):
        left = remaining(deadline)
        if left < 5:
            raise DeadlineExceeded(f"job deadline reached before {path} call")
        # per-stage cap: a stalled call is abandoned early and retried instead of eating the whole budget
        timeout = max(5.0, min(float(s.call_timeout_s), float(timeout_s or s.call_timeout_s), left - 2))
        headers = {"Authorization": f"Bearer {s.openai_api_key}", "Content-Type": "application/json"}
        url = f"{s.openai_base_url.rstrip('/')}/{path}"
        idle = float(getattr(s, "stream_idle_s", 0) or 0)
        try:
            if idle > 0 and path == "responses":
                return _http_stream(url, body, min(idle, timeout), timeout, headers)
            return json.loads(_http(url, body, timeout, headers))
        except urllib.error.HTTPError as e:
            detail = e.read().decode(errors="replace")[:300]
            if e.code == 429 and _quota(detail):
                # NO CREDITS IS NOT A RATE LIMIT (2026-11-24: the account ran dry; every plan waited its whole deadline,
                # ~300 s, before failing). Stated at once so the doctor and the operator see the real cause.
                raise ProviderError("PROVIDER_QUOTA", "provider account has no credits left", False) from None
            transient = e.code in (408, 409, 429, 500, 502, 503, 504)
            limited = e.code in RATE_LIMIT_CODES
            if transient and (attempt < len(backoff) or limited) and attempt < MAX_PROVIDER_ATTEMPTS - 1:
                # a rate limit is waited out while the job has time; other faults keep their three tries
                wait = _backoff(attempt) if limited else backoff[attempt]
                ra = e.headers.get("Retry-After") if e.headers else None
                if ra and ra.strip().isdigit():
                    wait = max(wait, int(ra.strip()))
                if remaining(deadline) > wait + 10:
                    time.sleep(wait)
                    continue
            if e.code in (401, 403):
                raise ProviderError("PROVIDER_AUTH", f"HTTP {e.code} {detail}", False) from None
            if transient:
                raise ProviderError("PROVIDER_UNAVAILABLE", f"HTTP {e.code} {detail}", True) from None
            raise ProviderError("PROVIDER_REJECTED", f"HTTP {e.code} {detail}", False) from None
        except (ConnectionError, TimeoutError, urllib.error.URLError, OSError) as e:
            wait = backoff[attempt] if attempt < len(backoff) else 0
            if attempt < len(backoff) and attempt < MAX_PROVIDER_ATTEMPTS - 1 and remaining(deadline) > wait + 10:
                time.sleep(wait)
                continue
            raise ProviderError("PROVIDER_UNAVAILABLE", f"network: {type(e).__name__}", True) from None
    raise ProviderError("PROVIDER_UNAVAILABLE", "retries exhausted", True)


def llm_json(step: dict, model: str, effort: str, system: str, user: object, schema: dict, name: str,
             max_out: int = 16000, deadline: float | None = None, timeout_s: float | None = None,
             after: list[dict] | None = None) -> dict:
    """`after`: further messages sent after the (system, user) pair. A call that repeats an earlier call's exact system
    and user text and adds its own instructions here shares that call's prompt prefix, so the provider can serve the
    repeated part from its prompt cache (REPAIR after AUTHOR, 2026-12-02)."""
    s = settings()
    if s.budget_usd and spent() >= s.budget_usd:
        raise BudgetExceeded(f"budget reached: {spent():.3f}$ / {s.budget_usd}$")
    body = {
        "model": model,
        "input": [{"role": "system", "content": system},
                  {"role": "user", "content": user if isinstance(user, str) else json.dumps(user, ensure_ascii=False)},
                  *(after or [])],
        "text": {"format": {"type": "json_schema", "name": name, "schema": schema, "strict": True}},
        "max_output_tokens": max_out,
        "store": False,
    }
    if effort and effort != "-":
        body["reasoning"] = {"effort": effort}
    t0 = time.time()
    resp = _openai("responses", body, deadline, timeout_s)
    usage = resp.get("usage") or {}
    c = cost_of(model, usage)
    add_spend(c)
    step.update({
        "model": model, "effort": effort or "-", "seconds": round(time.time() - t0, 1),
        "input_tokens": usage.get("input_tokens", 0),
        "cached_tokens": (usage.get("input_tokens_details") or {}).get("cached_tokens", 0),
        "output_tokens": usage.get("output_tokens", 0),
        "reasoning_tokens": (usage.get("output_tokens_details") or {}).get("reasoning_tokens", 0),
        "cost_usd": round(c, 5),
    })
    parts = [p for it in resp.get("output", []) if it.get("type") == "message" for p in it.get("content", [])]
    if any(p.get("type") == "refusal" for p in parts):
        raise ProviderError("PROVIDER_REFUSED", f"{name}: the model refused", False)
    if resp.get("status") != "completed":
        reason = (resp.get("incomplete_details") or {}).get("reason", resp.get("status"))
        code = "OUTPUT_LIMIT" if reason == "max_output_tokens" else "PROVIDER_INCOMPLETE"
        raise ProviderError(code, f"{name}: {reason}", code != "OUTPUT_LIMIT")
    text = "".join(p.get("text", "") for p in parts if p.get("type") == "output_text")
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        raise ProviderError("PROVIDER_BAD_OUTPUT", f"{name}: output is not valid JSON", True) from None


EMBEDDING_MODEL = "text-embedding-3-small"
EMBEDDING_DIMENSIONS = 1536


def embed(texts: list[str], deadline: float | None = None) -> tuple[list[list[float]], dict]:
    resp = _openai("embeddings", {"model": EMBEDDING_MODEL, "input": texts}, deadline)
    usage = resp.get("usage") or {}
    add_spend(usage.get("total_tokens", 0) * settings().prices.get("text-embedding-3-small", (0.02,))[0] / 1e6)
    return [d["embedding"] for d in resp["data"]], usage


# ================================================================ text utils
APOS = re.compile(r"[ʻʼ‘’`´']")
TOKEN = re.compile(r"[a-zа-яёўқғҳ0-9]+", re.I)


def norm(s: str) -> str:
    return re.sub(r"\s+", " ", APOS.sub("'", (s or "").lower())).strip()


def toks(s: str) -> list[str]:
    return TOKEN.findall(norm(s))


def as_list(v) -> list:
    if v is None:
        return []
    if isinstance(v, list):
        return v
    if isinstance(v, str):
        return [v] if v.strip() else []
    return [v]


def quote_ok(quote: str, case_norm: str) -> bool:
    q = norm(quote)
    if not q:
        return False
    if q in case_norm:
        return True
    qt = toks(q)
    if not qt:
        return False
    ct = set(toks(case_norm))
    return sum(t in ct for t in qt) / len(qt) >= 0.85


# ================================================================ privacy scrub (before any provider call)
PRIVACY_PATTERNS = [
    ("phone", re.compile(r"(?:\+?998[\s-]?)?\(?\d{2}\)?[\s-]?\d{3}[\s-]?\d{2}[\s-]?\d{2}\b")),
    ("email", re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.]+\b")),
    ("passport", re.compile(r"\b[A-ZА-Я]{2}\s?\d{7}\b")),
    ("pinfl", re.compile(r"\b\d{14}\b")),
    # labelled date of birth (clinical dates such as surgery dates are kept)
    ("dob", re.compile(r"\b(?i:tug['ʻ’`]?ilgan\s+sana(?:si)?|туғилган\s+сана(?:си)?|date\s+of\s+birth|d\.?o\.?b\.?|"
                       r"дата\s+рождения)\s*[:\-–]?\s*\d{1,2}[./-]\d{1,2}[./-]\d{2,4}")),
    # labelled full name: label + 2-3 capitalised words ("Patient: Female, 67" is NOT removed)
    ("name", re.compile(r"\b(?i:bemor|patient|пациент(?:ка)?|бемор|ф\.?\s?и\.?\s?о\.?|f\.?\s?i\.?\s?sh\.?|"
                        r"ism(?:i)?|familiya(?:si)?|name)\s*[:\-–]\s*"
                        r"[A-ZА-ЯЁЎҚҒҲ][\w'ʻ’`ʼ-]+(?:\s+[A-ZА-ЯЁЎҚҒҲ][\w'ʻ’`ʼ-]+){1,2}")),
]


def prepare(case: str, known_identifiers: list[str] | None = None) -> tuple[str, list[dict]]:
    """Remove direct identifiers. `known_identifiers` (e.g. the patient's name from the platform record) are removed
    verbatim first — the platform knows them, a regex never fully can."""
    removed = []
    out = case
    # patterns first: a known surname removed first would break the "label + full name" pattern for the first name
    for kind, rx in PRIVACY_PATTERNS:
        for _ in rx.findall(out):
            removed.append({"kind": kind})
        out = rx.sub(f"[{kind.upper()} REMOVED]", out)
    # then every known identifier, whole and word by word ("Vali Aliyev" also removes a lone "Aliyev")
    idents: set[str] = set()
    for i in known_identifiers or []:
        i = (i or "").strip()
        if len(i) >= 3:
            idents.add(i)
            idents |= {w for w in re.split(r"\s+", i) if len(w) >= 3}
    for ident in sorted(idents, key=len, reverse=True):
        # Uzbek/Russian names inflect (Aliyevga, Aliyevning, Алиеву): allow a short suffix on identifiers of 4+ letters
        suffix = r"[\w'ʻ’`ʼ]{0,6}" if len(ident) >= 4 else ""
        rx = re.compile(r"(?<![\w])" + re.escape(ident) + suffix + r"(?![\w])", re.I)
        if rx.search(out):
            removed.append({"kind": "known_identifier"})
            out = rx.sub("[IDENTIFIER REMOVED]", out)
    return out, removed


# ================================================================ registry row helpers
# SOURCE-ENRICHMENT RECORDING STATE (root 2026-11-29). The platform marks a stored list that still equals its
# pinned, unreviewed primary-source packet `recorded_source_unreviewed` (registry_recording.safety_metadata). The
# export carried only the raw lists and the state was recomputed here as `recorded`. The backend export
# (registry_dose_review_export.export_canonical_rows) now writes a `source_enrichment` object on each such row:
#   {contract, source_contract, packet_sha256, state, fields, fields_sha256}
# `fields_sha256` binds the row identity, the packet pin and the exact exported value of every named field. Which
# values are unreviewed is decided by the backend alone; this service holds no packet and judges no value.
# The object can only LOWER a state. A row without the key is read exactly as before. A row whose object is
# malformed or does not match the row (stale, edited, moved to another row) has an unknown review state: every
# listed safety value is shown as `recorded_source_unreviewed` and an empty list as `not_recorded`, never `recorded`.
SOURCE_ENRICHMENT_KEY = "source_enrichment"
SOURCE_ENRICHMENT_EXPORT_CONTRACT = "registry-source-enrichment-export/1"
SOURCE_ENRICHMENT_SOURCE_CONTRACT = "registry-source-enrichment/1"
RECORDED_SOURCE_UNREVIEWED = "recorded_source_unreviewed"
SAFETY_METADATA_FIELDS = ("contraindications", "precautions")
SOURCE_ENRICHMENT_FIELDS = ("applicable_conditions", "contraindications", "precautions")
_SOURCE_ENRICHMENT_KEYS = frozenset({"contract", "source_contract", "packet_sha256", "state", "fields", "fields_sha256"})
_SHA256_HEX = re.compile(r"[0-9a-f]{64}")
_NULL_PLACEHOLDER = re.compile(r"None(?:\s*\([^()]*\))?")


def _stored_state(value) -> str:
    """recorded / recorded_none / not_recorded of one stored safety list (the platform's registry_recording)."""
    if not isinstance(value, (list, tuple)):
        return "not_recorded"
    if not value:
        return "recorded_none"
    entries = [str(item).strip() for item in value if item is not None]
    return "recorded" if any(entry and not _NULL_PLACEHOLDER.fullmatch(entry) for entry in entries) else "not_recorded"


def source_enrichment_fields(r: dict) -> tuple[str, ...] | None:
    """The fields a row's `source_enrichment` object marks unreviewed.

    () when the row carries no object. None when it carries one that is malformed or does not match the row: the
    caller must then treat the row's review state as unknown. Never raises.
    """
    if not isinstance(r, dict) or SOURCE_ENRICHMENT_KEY not in r:
        return ()
    envelope, exercise_id = r[SOURCE_ENRICHMENT_KEY], r.get("exercise_id")
    if not isinstance(exercise_id, str) or not exercise_id or exercise_id != exercise_id.strip():
        return None
    if not isinstance(envelope, dict) or set(envelope) != _SOURCE_ENRICHMENT_KEYS:
        return None
    fields, packet = envelope["fields"], envelope["packet_sha256"]
    if (envelope["contract"] != SOURCE_ENRICHMENT_EXPORT_CONTRACT
            or envelope["source_contract"] != SOURCE_ENRICHMENT_SOURCE_CONTRACT
            or envelope["state"] != RECORDED_SOURCE_UNREVIEWED
            or not isinstance(packet, str) or not _SHA256_HEX.fullmatch(packet)
            or not isinstance(envelope["fields_sha256"], str)
            or not isinstance(fields, list) or not fields or any(not isinstance(f, str) for f in fields)
            or fields != sorted(set(fields)) or not set(fields) <= set(SOURCE_ENRICHMENT_FIELDS)):
        return None
    # The object describes a stored list of values; it cannot describe a null, an empty list or a placeholder.
    if any(not isinstance(r.get(f), list) or not r[f] for f in fields):
        return None
    if any(_stored_state(r[f]) != "recorded" for f in fields if f in SAFETY_METADATA_FIELDS):
        return None
    payload = {"contract": SOURCE_ENRICHMENT_EXPORT_CONTRACT, "source_contract": SOURCE_ENRICHMENT_SOURCE_CONTRACT,
               "packet_sha256": packet, "state": RECORDED_SOURCE_UNREVIEWED, "exercise_id": exercise_id,
               "values": {f: r[f] for f in fields}}
    try:
        encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
        digest = hashlib.sha256(encoded.encode("utf-8")).hexdigest()
    except (TypeError, ValueError):
        return None
    return tuple(fields) if digest == envelope["fields_sha256"] else None


def registry_safety_metadata(r: dict) -> dict:
    """Carry stored safety data without truncation or treating missing data as clearance.

    Recording states follow the platform's registry_recording contract. Raw values
    are retained separately: even a placeholder's qualifier is not silently lost.
    An empty list describes storage, not proof that no contraindications exist.
    `recorded_source_unreviewed` comes from the backend's exported `source_enrichment`
    object (above), never from a judgement made here; `conditions_recording` states the
    same for the condition list and is present only then.
    """
    fields = SAFETY_METADATA_FIELDS
    states = {field: _stored_state(r.get(field)) for field in fields}
    conditions_unreviewed = False
    if isinstance(r, dict) and SOURCE_ENRICHMENT_KEY in r:
        marked = source_enrichment_fields(r)
        if marked is None:
            # Unknown review state: no value on this row may read as reviewed, no empty list as a reviewed "none".
            states = {field: RECORDED_SOURCE_UNREVIEWED if state == "recorded" else "not_recorded"
                      for field, state in states.items()}
            conditions_unreviewed = bool(as_list(r.get("applicable_conditions")))
        else:
            for field in fields:
                if field in marked:
                    states[field] = RECORDED_SOURCE_UNREVIEWED
            conditions_unreviewed = "applicable_conditions" in marked
    return {**{field: deepcopy(r.get(field)) for field in fields},
            "safety_metadata_recording": states,
            **({"conditions_recording": RECORDED_SOURCE_UNREVIEWED} if conditions_unreviewed else {}),
            "allowed_phases": deepcopy(r.get("allowed_phases"))}


# V1259 REGISTRY KNOWLEDGE (concurrent release, merged 2026-11-29). The expanded registry records, per row, ICF
# codes, the sources it names, progression links and a safety profile (clinical_profile.safety). They are carried
# to AUTHOR and VERIFY as recorded: whole values, no item dropped, no value rewritten. A key is present only when
# the row records something for it, so a row exported without these columns gives exactly the earlier card.
# `governance_tier` is the release's own admission label (AUTO_APPROVED / REVIEW_REQUIRED). It is passed on under
# its own name and is NOT a review: no dose rule reads it (engine.has_current_dose_review reads receipts only).
KNOWLEDGE_TEXT_FIELDS = ("evidence_level", "evidence_source", "progression_criteria", "next_exercise_id",
                         "prerequisite_exercise_id", "governance_tier")
KNOWLEDGE_LIST_FIELDS = ("icf_codes", "evidence_pmids")

# WHO ICF category codes: component letter (b=body functions, s=body structures, d=activities/participation,
# e=environmental factors) followed by 3 digits (2nd level, e.g. b730), 4 digits (3rd level, e.g. b2801),
# or 5 digits (4th level, e.g. b28016 Pain in joints, s75011). Rejects 1-2 digits, 6+ digits, invalid prefixes,
# or embedded alphanumerics.
ICF_CODE_RE = re.compile(r"(?<![A-Za-z0-9_])([bsde]\d{3,5})(?![A-Za-z0-9_])", re.I)
ICF_CODE_EXACT_RE = re.compile(r"^[bsde]\d{3,5}$", re.I)


def extract_icf_codes(text: str | None) -> list[str]:
    """Extract unique lowercase WHO ICF 3- to 5-digit category codes from text, preserving order."""
    if not isinstance(text, str) or not text:
        return []
    seen: set[str] = set()
    out: list[str] = []
    for m in ICF_CODE_RE.finditer(text):
        code = m.group(1).lower()
        if code not in seen:
            seen.add(code)
            out.append(code)
    return out


def normalize_icf_codes(value) -> list[str]:
    """Retain every valid WHO ICF 3- to 5-digit code from a list or JSON string; reject malformed tokens."""
    if isinstance(value, str):
        stripped = value.strip()
        if stripped.startswith("["):
            try:
                value = json.loads(stripped)
            except ValueError:
                return []
    seen: set[str] = set()
    out: list[str] = []
    for item in as_list(value):
        if not isinstance(item, str):
            continue
        code = item.strip().lower()
        if ICF_CODE_EXACT_RE.fullmatch(code) and code not in seen:
            seen.add(code)
            out.append(code)
    return out


def clinical_profile_context(profile, language: str = "en"):
    """Retain clinical scope verbatim; send only separately labelled relevant locales.

    Planning and verification run in English. Other locale instructions are not
    alternative prescribing authority. Unknown nonlocale fields remain intact.
    Missing English is never manufactured or relabelled from another locale.
    """
    locales = {"en", "ru", "uz", "uz-Latn", "uz-Cyrl"}
    if isinstance(profile, dict):
        if profile and set(profile).issubset(locales):
            selected = {key: value for key, value in profile.items() if key in {"en", language}}
            return deepcopy(selected if selected else profile)
        return {key: clinical_profile_context(value, language) for key, value in profile.items()}
    if isinstance(profile, list):
        return [clinical_profile_context(value, language) for value in profile]
    return deepcopy(profile)


def registry_knowledge(r: dict) -> dict:
    from .prescription_authority import prescribing_profile, prescribing_row
    out: dict = {}
    if not isinstance(r, dict):
        return out
    # Apply source dispositions before copying top-level aliases as well as the
    # nested profile. Otherwise a held progression can re-enter AUTHOR/VERIFY
    # through progression_criteria despite its profile counterpart being removed.
    r = prescribing_row(r)
    icf = normalize_icf_codes(r.get("icf_codes"))
    if icf:
        out["icf_codes"] = icf
    if isinstance(r.get("evidence_pmids"), (list, tuple)) and r["evidence_pmids"]:
        out["evidence_pmids"] = deepcopy(list(r["evidence_pmids"]))
    for key in KNOWLEDGE_TEXT_FIELDS:
        if isinstance(r.get(key), str) and r[key].strip():
            out[key] = r[key]
    rank = r.get("difficulty_rank")
    if isinstance(rank, int) and not isinstance(rank, bool):
        out["difficulty_rank"] = rank
    profile = r.get("clinical_profile")
    if isinstance(profile, dict) and profile:
        out["recorded_clinical_profile"] = {
            "authority": "recorded_unreviewed_context_not_dose_bounds",
            "profile": clinical_profile_context(prescribing_profile(profile)),
        }
    safety = profile.get("safety") if isinstance(profile, dict) else None
    if isinstance(safety, dict):
        stop = safety.get("stop_criteria")
        if isinstance(stop, list) and stop:
            out["stop_criteria"] = deepcopy(stop)
        flags = safety.get("red_flags")
        if isinstance(flags, list) and flags and flags != stop:      # the release often stores one list under both
            out["red_flags"] = deepcopy(flags)
        if isinstance(safety.get("vital_sign_monitoring"), str) and safety["vital_sign_monitoring"].strip():
            out["vital_sign_monitoring"] = safety["vital_sign_monitoring"]
        recorded = {name: deepcopy(safety[f"{name}_contraindications"]) for name in ("absolute", "relative")
                    if isinstance(safety.get(f"{name}_contraindications"), list) and safety[f"{name}_contraindications"]}
        if recorded:
            out["profile_contraindications"] = recorded
        if isinstance(safety.get("clinician_clearance_required"), bool):
            out["clinician_clearance_required"] = safety["clinician_clearance_required"]
    return out


REPEAT_MARK = "=same as "


def compact_for_model(obj, min_chars: int = 40):
    """One copy of each repeated value in ONE card or verify item, for the model only (never for code).

    The registry stores the same text several times per row (stop criteria under safety, red_flags and the localized
    block; contraindications at the top and in the profile; functional_purpose = therapeutic_objectives; the
    instruction text in the profile and again as instructions_en). Measured 2026-12-03 on 800 rows: ~10% of a card.
    A later exact repeat (JSON length >= min_chars) becomes "=same as <path of the first copy>"; nothing is dropped
    without a pointer, nothing is rewritten, and the first copy keeps its place. Applied to a deep copy."""
    seen: dict[str, str] = {}

    def walk(x, path: str):
        if isinstance(x, (str, list, dict)):
            key = json.dumps(x, sort_keys=True, ensure_ascii=False)
            if len(key) >= min_chars:
                if key in seen:
                    return REPEAT_MARK + seen[key]
                seen[key] = path or "."
        if isinstance(x, dict):
            return {k: walk(v, f"{path}.{k}" if path else k) for k, v in x.items()}
        if isinstance(x, list):
            return [walk(v, f"{path}[{i}]") for i, v in enumerate(x)]
        return x
    return walk(deepcopy(obj), "")


def expand_from_model(obj):
    """The exact inverse of compact_for_model (tests and audits: proves nothing was lost)."""
    root = deepcopy(obj)

    def get(path: str):
        x = root
        for part in re.findall(r"[^.\[\]]+|\[\d+\]", path):
            x = x[int(part[1:-1])] if part.startswith("[") else x[part]
        return x

    def walk(x):
        if isinstance(x, str) and x.startswith(REPEAT_MARK):
            return walk(deepcopy(get(x[len(REPEAT_MARK):])))
        if isinstance(x, dict):
            return {k: walk(v) for k, v in x.items()}
        if isinstance(x, list):
            return [walk(v) for v in x]
        return x
    return walk(root)


def card(r: dict) -> dict:
    return {
        "exercise_id": r["exercise_id"], "name": r["canonical_name"], "body_region": r.get("body_region"),
        "category": r.get("category"), "conditions": deepcopy(r.get("_codes") or as_list(r.get("applicable_conditions"))),
        "general_purpose": bool(r.get("_general")),
        **registry_safety_metadata(r),
        "equipment": deepcopy(as_list(r.get("equipment_needed"))), "supervision": r.get("supervision_level"),
        "safety_level": r.get("safety_level"),
        **registry_knowledge(r),
    }


# ================================================================ external evidence (never invented: failure -> gap)
DRUG_KEYWORDS = re.compile(r"hypoglyc|dizz|syncope|orthostat|hypotens|bradycard|heart rate|bleed|fall|fatigue|"
                           r"lactic|muscle|myopath|tendon|exercise|exertion|balance|vision|sedat|drows", re.I)


def openfda_warnings(drug: str, max_sentences: int = 4) -> dict:
    """The label's exercise-relevant warnings (kept for a day when a label was found)."""
    return cached_query(f"openfda|{max_sentences}|{drug}", lambda: _openfda_warnings(drug, max_sentences),
                        lambda res: res.get("status") == "ok")


def _openfda_warnings(drug: str, max_sentences: int = 4) -> dict:
    q = urllib.parse.quote(f'openfda.generic_name:"{drug}"')
    try:
        d = json.loads(_http(f"https://api.fda.gov/drug/label.json?search={q}&limit=1", timeout=20))
        lab = (d.get("results") or [{}])[0]
    except Exception as e:  # noqa: BLE001
        return {"drug": drug, "status": "gap", "reason": f"openFDA unavailable/no label ({type(e).__name__})", "sentences": []}
    # the sentences come from ONE label section, so the citation names exactly where they are written
    # (platform evidence id: fdalabel:<set_id>:v<version>:<section>)
    best_section, sents = "", []
    for section in ("warnings_and_cautions", "warnings", "precautions", "adverse_reactions"):
        text = " ".join(lab.get(section, []))
        hits = [s.strip() for s in re.split(r"(?<=[.!?])\s+", text) if DRUG_KEYWORDS.search(s) and 30 < len(s) < 400]
        if len(hits) > len(sents):
            best_section, sents = section, hits
    set_id, version = str(lab.get("set_id") or ""), str(lab.get("version") or "")
    # the label's own DRUG INTERACTIONS section (DrMaruf's audit 2026-11-22: clobazam's label names omeprazole, yet the
    # plan listed no interaction - only exercise-keyword sentences were ever read)
    interaction_text = " ".join(lab.get("drug_interactions", []))[:20000]
    return {"drug": drug, "status": "ok" if sents else "gap", "reason": "" if sents else "no exercise-relevant sentence",
            "interaction_text": interaction_text,
            "sentences": sents[:max_sentences], "source": "openFDA drug label", "section": best_section,
            "set_id": set_id, "version": version, "effective_time": str(lab.get("effective_time") or ""),
            "url": f"https://dailymed.nlm.nih.gov/dailymed/lookup.cfm?setid={set_id}" if set_id else ""}


# NLM publication types that mark a retraction (https://www.nlm.nih.gov/bsd/policy/errata.html; the same set the
# platform excludes, retraction_metadata.RETRACTION_PUBLICATION_TYPES)
RETRACTION_TYPES = frozenset({"retracted publication", "retraction notice", "retraction of publication"})
RETRACTION_COMMENT_REFTYPES = frozenset({
    "retractionin", "retractionof", "partialretractionin", "partialretractionof",
})

_pmid_cache_lock = threading.Lock()
_pmid_cache: dict[str, tuple[float, dict]] = {}
_PMID_CACHE_MAX = 6000            # the registry cites 472 PMIDs (2026-12-04); room for search results too
_PMID_CACHE_TTL_S = 24 * 3600.0   # a retraction is noticed within a day (prewarm refreshes daily)

# EVIDENCE CACHE ON DISK (2026-12-04). Only definitive answers are kept: an article record (ok / no_abstract /
# retracted / not_found), a PubMed search that answered, an openFDA label found. A network or parse failure is never
# kept (it would hide evidence for a day). Entries carry wall-clock time, so the age survives a restart; an entry
# older than the TTL is ignored and refetched. Bounded: the oldest entries are dropped past the limit.
_query_cache_lock = threading.Lock()
_query_cache: dict[str, tuple[float, dict]] = {}
_QUERY_CACHE_MAX = 4000
_disk_state: dict = {}


def _cache_file() -> str:
    try:
        return settings().pubmed_cache_file or ""
    except Exception:  # noqa: BLE001
        return ""


def _load_disk_cache() -> None:
    """Merge the disk file into memory when it changed since this process last read or wrote it (a daily prewarm
    run in another process reaches a running service without a restart). Per key the newer entry wins."""
    path = _cache_file()
    if not path:
        return
    try:
        mtime = os.stat(path).st_mtime_ns
    except OSError:
        return
    if _disk_state.get("mtime") == mtime:
        return
    try:
        data = json.loads(open(path, encoding="utf-8").read())
    except (OSError, ValueError):
        return
    _disk_state["mtime"] = mtime
    wall, mono = time.time(), time.monotonic()
    for store, lock, key in ((_pmid_cache, _pmid_cache_lock, "pmids"), (_query_cache, _query_cache_lock, "queries")):
        with lock:
            for k, item in (data.get(key) or {}).items():
                try:
                    ts, rec = item
                    age = wall - float(ts)
                except (TypeError, ValueError):
                    continue
                if 0 <= age < _PMID_CACHE_TTL_S and isinstance(rec, dict):
                    held = store.get(k)
                    if held is None or held[0] < mono - age:
                        store[k] = (mono - age, rec)


def _save_disk_cache() -> None:
    path = _cache_file()
    if not path:
        return
    _load_disk_cache()          # keep what another process (prewarm) wrote since our last read
    wall, mono = time.time(), time.monotonic()
    with _pmid_cache_lock:
        pm = {k: [wall - (mono - ts), rec] for k, (ts, rec) in _pmid_cache.items()}
    with _query_cache_lock:
        qs = {k: [wall - (mono - ts), rec] for k, (ts, rec) in _query_cache.items()}
    tmp = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"
    try:
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"format": 1, "pmids": pm, "queries": qs}, f, ensure_ascii=False)
        os.replace(tmp, path)
        _disk_state["mtime"] = os.stat(path).st_mtime_ns
    except OSError:
        try:
            os.remove(tmp)
        except OSError:
            pass


def cached_query(key: str, fetch, keep) -> dict:
    """fetch() once per key per TTL; the answer is kept only when keep(answer) says it is definitive."""
    _load_disk_cache()
    now = time.monotonic()
    with _query_cache_lock:
        hit = _query_cache.get(key)
        if hit is not None and now - hit[0] < _PMID_CACHE_TTL_S:
            return deepcopy(hit[1])
    res = fetch()
    if keep(res):
        with _query_cache_lock:
            _query_cache.pop(key, None)
            _query_cache[key] = (time.monotonic(), deepcopy(res))
            while len(_query_cache) > _QUERY_CACHE_MAX:
                _query_cache.pop(next(iter(_query_cache)))
        _save_disk_cache()
    return res


def clear_pubmed_pmid_cache() -> None:
    """Clear the in-process verified-PMID cache (primarily for deterministic tests)."""
    with _pmid_cache_lock:
        _pmid_cache.clear()
    with _query_cache_lock:
        _query_cache.clear()
    _disk_state.pop("mtime", None)


def _is_retracted_article(art) -> bool:
    """True when NCBI XML marks an article as retracted via PublicationType or CommentsCorrections."""
    for x in art.findall(".//PublicationType"):
        if (x.text or "").strip().casefold() in RETRACTION_TYPES:
            return True
    for cc in art.findall(".//CommentsCorrections"):
        if (cc.attrib.get("RefType") or "").strip().casefold() in RETRACTION_COMMENT_REFTYPES:
            return True
    return False


def pubmed_fetch_pmids(pmids: list[str], *, deadline: float | None = None, refresh: bool = False) -> dict[str, dict]:
    """Retrieve exact PMIDs via NCBI efetch.fcgi with retraction checks and a bounded TTL cache.

    Never caches transient network/XML failures, never accepts retracted articles or articles without
    an abstract as status='ok', and respects the shared NCBI rate limiter and job deadline.
    """
    ordered: list[str] = []
    seen: set[str] = set()
    for raw in pmids or []:
        p = str(raw or "").strip()
        if p.isdigit() and p not in seen:
            seen.add(p)
            ordered.append(p)
    if not ordered:
        return {}

    _load_disk_cache()
    now = time.monotonic()
    out: dict[str, dict] = {}
    uncached: list[str] = []
    with _pmid_cache_lock:
        for p in ordered:
            hit = _pmid_cache.get(p)
            if hit is not None and not refresh and (now - hit[0]) < _PMID_CACHE_TTL_S:
                # Refresh insertion order for bounded LRU eviction.
                _pmid_cache[p] = _pmid_cache.pop(p)
                out[p] = dict(hit[1])
            else:
                if hit is not None:
                    _pmid_cache.pop(p, None)
                uncached.append(p)

    if not uncached:
        return out
    if deadline is not None and remaining(deadline) <= 3.0:
        return out

    base = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/"
    timeout = min(25.0, max(1.0, remaining(deadline) - 1.0)) if deadline is not None else 25.0
    try:
        root = ET.fromstring(_http(f"{base}efetch.fcgi?db=pubmed&retmode=xml&id={','.join(uncached)}", timeout=timeout))
    except Exception:  # noqa: BLE001 - transient failure; do not poison cache
        return out

    fetched: dict[str, dict] = {}
    for art in root.findall(".//PubmedArticle"):
        pmid = (art.findtext(".//PMID") or "").strip()
        if not pmid:
            continue
        t = art.find(".//ArticleTitle")
        title = "".join(t.itertext()).strip() if t is not None else ""
        abstract = " ".join(
            "".join(a.itertext()).strip()
            for a in art.findall(".//AbstractText")
            if "".join(a.itertext()).strip()
        )
        types = [x.text or "" for x in art.findall(".//PublicationType")]
        year = (art.findtext(".//PubDate/Year") or art.findtext(".//PubDate/MedlineDate") or "")[:4]
        journal = art.findtext(".//Journal/Title") or ""
        if _is_retracted_article(art):
            fetched[pmid] = {"pmid": pmid, "status": "retracted", "retraction_status": "retracted", "types": types}
        elif not abstract:
            fetched[pmid] = {"pmid": pmid, "status": "no_abstract", "retraction_status": "pubmed_current",
                             "title": title, "year": year, "journal": journal, "types": types}
        else:
            fetched[pmid] = {"pmid": pmid, "status": "ok", "retraction_status": "pubmed_current",
                             "title": title, "year": year, "journal": journal, "abstract": abstract, "types": types}

    for p in uncached:
        if p not in fetched:
            fetched[p] = {"pmid": p, "status": "not_found", "retraction_status": "not_found"}

    ts = time.monotonic()
    with _pmid_cache_lock:
        for p, rec in fetched.items():
            _pmid_cache.pop(p, None)
            _pmid_cache[p] = (ts, dict(rec))
            while len(_pmid_cache) > _PMID_CACHE_MAX:
                _pmid_cache.pop(next(iter(_pmid_cache)))
    _save_disk_cache()
    for p, rec in fetched.items():
        out[p] = dict(rec)
    return out


def pubmed_passage_from_record(rec: dict, query: str) -> dict | None:
    """Build a query-ranked passage dict from a verified NCBI article record, or None if unusable."""
    if not isinstance(rec, dict) or rec.get("status") != "ok":
        return None
    abstract = (rec.get("abstract") or "").strip()
    if not abstract:
        return None
    qt = set(toks(query))
    sents = re.split(r"(?<=[.!?])\s+", abstract)
    passage = " ".join(sorted(sents, key=lambda s: -len(qt & set(toks(s))))[:3])[:700]
    if not passage.strip():
        return None
    return {
        "pmid": rec["pmid"],
        "title": rec.get("title") or "",
        "year": rec.get("year") or "",
        "passage": passage,
        "journal": rec.get("journal") or "",
        "types": list(rec.get("types") or []),
        "retraction_status": "pubmed_current",
        "source_channel": "registry_guided_pubmed",
    }


def pubmed_passages(query: str, k: int = 2) -> dict:
    """Reviews/RCTs/guidelines; the k best abstract passages against the query (kept for a day when it answered)."""
    return cached_query(f"passages|{k}|{query}", lambda: _pubmed_passages(query, k), _definitive_search)


def _definitive_search(res: dict) -> bool:
    return res.get("status") == "ok" or res.get("reason") in ("no matching publication", "no abstracts")


def _pubmed_passages(query: str, k: int = 2) -> dict:
    base = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/"
    term = f"({query}) AND (systematic review[pt] OR randomized controlled trial[pt] OR guideline[pt] OR meta-analysis[pt]) AND humans[mh]"
    try:
        ids = json.loads(_http(f"{base}esearch.fcgi?db=pubmed&retmode=json&retmax=6&sort=relevance&term={urllib.parse.quote(term)}", timeout=20))["esearchresult"]["idlist"]
        if not ids:
            return {"query": query, "status": "gap", "reason": "no matching publication", "passages": []}
        time.sleep(0.4)
        root = ET.fromstring(_http(f"{base}efetch.fcgi?db=pubmed&retmode=xml&id={','.join(ids)}", timeout=25))
    except Exception as e:  # noqa: BLE001
        return {"query": query, "status": "gap", "reason": f"PubMed unavailable ({type(e).__name__})", "passages": []}
    docs = []
    for art in root.findall(".//PubmedArticle"):
        t = art.find(".//ArticleTitle")
        abstract = " ".join("".join(a.itertext()) for a in art.findall(".//AbstractText"))
        types = [x.text or "" for x in art.findall(".//PublicationType")]
        if _is_retracted_article(art):
            continue  # a retracted paper (or the notice) is never evidence; types read from NCBI in this job
        if abstract:
            docs.append({"pmid": art.findtext(".//PMID") or "", "title": "".join(t.itertext()) if t is not None else "",
                         "year": art.findtext(".//PubDate/Year") or "", "abstract": abstract,
                         "journal": art.findtext(".//Journal/Title") or "",
                         "types": types, "retraction_status": "pubmed_current"})
    qt = set(toks(query))
    for d in docs:
        sents = re.split(r"(?<=[.!?])\s+", d["abstract"])
        d["passage"] = " ".join(sorted(sents, key=lambda s: -len(qt & set(toks(s))))[:3])[:700]
        d["score"] = len(qt & set(toks(d["title"] + " " + d["abstract"])))
    docs.sort(key=lambda d: -d["score"])
    return {"query": query, "status": "ok" if docs else "gap", "reason": "" if docs else "no abstracts",
            "passages": [{k: d[k] for k in ("pmid", "title", "year", "passage", "journal", "types",
                                                    "retraction_status")} for d in docs[:k]]}


# ================================================================ JSON-schema helpers (strict structured outputs)
def obj(props: dict) -> dict:
    return {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}


S, I, B = {"type": "string"}, {"type": "integer"}, {"type": "boolean"}
NI = {"type": ["integer", "null"]}
NS = {"type": ["string", "null"]}


def arr(x: dict) -> dict:
    return {"type": "array", "items": x}


def enum(*v: str) -> dict:
    return {"type": "string", "enum": list(v)}
