"""Removing dead code is not a contract change: an older checkpoint still loads (N1).

The SPEC-ORCHESTRATOR gap continuation was unreachable under the three-call
contract, and its prompt, schemas, merge and dispatch plumbing were removed at
the root. Their last values had been part of the candidate contract hash, so a
plain deletion would have changed the hash, and every checkpoint persisted by
the build before (engine 7b590b4, hash d262c6da...) would have stopped its job as
CONTRACT_CHANGED although nothing any call SENDS had changed. The retired values
are frozen hash input (candidate_checkpoint._retired_contract_hash_inputs), so
the hash, and every persisted checkpoint, survive the removal.

PINNED. When a later commit really changes what a call sends, the hash moves and
in-flight checkpoints end CONTRACT_CHANGED at deploy (retryable, carried forward);
that commit updates the pin below and says so.

MOVED 2026-10-09 (LM-16): the AUTHOR and VERIFY prompts no longer promise a
"bounded repair" the three-call pipeline never makes - a refused claim is
withheld for the doctor. What the calls SEND changed, so the hash moved from
d262c6da... (which the N1 removal had preserved), and again in the same release
when the doctor-edit refresh began carrying the plan's reviewed registry
terminology (D3), to 65b16842....

MOVED 2026-10-11 (root L1, commit 513e06e): the AUTHOR wire schema now REQUIRES
presentation_texts and its prompt says the texts must be complete. On staging
(evidence/staging-probes/L1/before.txt) 3 of 4 AUTHOR answers omitted the field
and the 4th listed 10 disclosure texts only, because the optional field was sent
as anyOf[array, null]. What the AUTHOR call SENDS changed, so the hash moved from
65b16842... to the value below; a job checkpointed under 65b16842... ends
CONTRACT_CHANGED (retryable, carried forward) instead of resuming into the new
schema. Proven per commit: 0569d8e -> 65b16842..., 513e06e (L1) -> 41a6149d...,
df0d6e2 (L2) and 80977f3 (NEW-3) leave it at 41a6149d....

MOVED 2026-10-11 (combined release claude/release-20261011b): three root fixes
changed what the calls SEND and none of them moved this pin (each package ran
a narrower suite). Measured per merge step on the release: bee3006 (L1) and
9c2eae4 (gating) and 154956e (platform) leave 41a6149d...; 0ac71d6 (MED-1/MED-2:
the VERIFY omission schema gains fact_ids so an unscheduled current medicine is
named) -> eb0f20d8...; c19ddba (NEED-1: ASSESS gives every fact a fact_id and
writes ICF-levelled needs served by exercise/education/diet/monitoring/referral)
-> f1111b7e...; 7667c96 (REG-1: candidate references carry condition_fit) ->
the value below. A job checkpointed under 41a6149d... or 65b16842... ends
CONTRACT_CHANGED (retryable, carried forward).

MOVED 2026-10-11 (merge of ba17c35, medicines and safety roots): R1h gives each
fact its medicine_names, R1i adds an interaction's patient_fact_ids/evidence_ids
and the AUTHOR rule to report only interactions a supplied passage states, SAF-A
requires a safety domain's search terms to name its concern, D1 adds
patient_sex_by_source, and VERIFY-DATE judges a leaf whole and recomputes derived
assertions. Still three logical calls. 3adf200f... -> 842b92bd... (measured on
c97428c).

MOVED 2026-10-11 (merge of edc1383, needs and plan roots): EXT adds need_id to
Call 1 evidence questions and its prompt; CAD forbids placeholder prescription
prose in AUTHOR; PH tells ASSESS, AUTHOR and VERIFY that the activation hold is a
gate before day 1, never a phase; CON adds ASSESS case_restrictions and
SafetyAlert.binds_every_exercise. 842b92bd... -> 4f2687c4... (measured on
5b8b8f9; E4's trial merge measured the same).

MOVED 2026-10-11 (merge of 45d50de, platform roots, S8): every job of a stage
sends one cacheable prefix. AUTHOR's need_decisions and VERIFY's coverage use
static shapes (the job's identities travel in the input and the server binds
them; presentation_fidelity is an array of rows). Staging measured 0 cached
tokens on AUTHOR and VERIFY because the per-job enums headed the prefix.
4f2687c4... -> 96bd976f... (measured on the merge).

MOVED 2026-10-11 (merge of 59e38eb/1e81e70, registry and media roots): REG-2 adds
Exercise.instructions_basis to the AUTHOR schema and prompt; FIT-1 bumps the
retrieval contract version. 96bd976f... -> the value below (measured on the merge).

MOVED 2026-10-12 (next release claude/next-release-20261011c): E7's 4.4/UI-R8 (c0f3659: a
continuation states change_from_previous_phase; AUTHOR and VERIFY schemas and prompts) and T4
(11d99c7: a safety concern carries its words) changed what the calls SEND. Measured per commit:
a9d9869 (staging) and 03a0812 -> 1527a916...; c0f3659 -> 07fa27f6...; 11d99c7, 5f50a9a, 3b46a4d and
the V1-BOOT, PERM-N, V1-REG, LANG-2, LANG-1, R-L1 and R-B1 commits -> 3e38ed04.... A staging job
checkpointed under 1527a916... ends CONTRACT_CHANGED at deploy (retryable, carried forward).

MOVED 2026-10-12 (contract conformance + four-language AUTHOR wire): every presented plan text of
the AUTHOR wire is {en, ru, uz, uz_cyrl} and the free presentation_texts list is gone (staging job
78dc2e0b: 8 pairs for 105 presented paths); statements carry minItems 1 (a wire-valid empty list
the server stopped on). What AUTHOR SENDS changed: 3e38ed04... (ed6c99a, the deployed staging engine) ->
ebb2dcbd... (d584f99) -> the value below (the follow-up withdrew phases minItems and the required
provenance ids: they forced fabricated phases on an abstention and invented ids on an UNSUPPORTED
statement). A staging job checkpointed under 3e38ed04... ends CONTRACT_CHANGED at deploy
(retryable, carried forward) instead of resuming into the four-language wire.

MOVED 2026-10-18 (information-state preservation): AUTHOR now distinguishes
unprovided/undocumented information from confirmed clinical absence in every
language, in its shared prompt and four-language schema. What AUTHOR SENDS
changed: 67aa9133... -> 878b630e.... The old fingerprint must end
CONTRACT_CHANGED; only a checkpoint naming the current contract can retain an
otherwise harmless retired gap entry. No historical fingerprint is aliased.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.features.plan_generation.infrastructure.candidate_checkpoint import (
    CheckpointContractChanged,
    SqlCandidateCheckpoint,
    candidate_contract_hash,
)

# candidate_contract_hash() of engine 7b590b4, the last build that held the gap
# continuation's code; the N1 removal left it unchanged (fork D, both commits).
HASH_WRITTEN_BEFORE_THE_REMOVAL = "d262c6da216b31aef1aa9d9a00babbd99965eb619a0524e48522f09baae612cb"
# The prompts stopped promising a repair (LM-16); staging engine 61743d54 runs it.
HASH_BEFORE_THE_REQUIRED_TRANSLATIONS = "65b16842aa4bf0871c60a857a3c2cd9135451fbd61aa5153ca364262b6eeb3be"
# The AUTHOR must return its four-language texts (root L1).
HASH_BEFORE_THE_COMBINED_RELEASE = "41a6149daa944895af2fcdab20edaa71b2f62c7741bdd9c2f39477704aebb287"
# MED-1/MED-2, NEED-1 and REG-1 changed what ASSESS, AUTHOR and VERIFY send.
HASH_BEFORE_THE_MEDICINE_ROOTS = "3adf200f48f1bc6c92f17cd70dceb2de95ff1e72978683e024fe78a2915b16cb"
# R1h, R1i, SAF-A, D1 and VERIFY-DATE.
HASH_BEFORE_THE_NEEDS_ROOTS = "842b92bd70153a4950377e65b4b7c5beb0059ad9faa83e3aa0322173efef3ad3"
# EXT, CAD, PH and CON.
HASH_BEFORE_ONE_SCHEMA_PER_STAGE = "4f2687c44fc25e6c74ee28081685f323f7cade3150b164500ff59ec7bd03af17"
# S8 (one schema per stage).
HASH_BEFORE_THE_REGISTRY_ROOTS = "96bd976f3f865cab975b732a401ffdc6104543b608880438e6209c416cd19095"
# REG-2 and FIT-1; the deployed staging release a9d9869 runs it.
HASH_BEFORE_THE_E7_ROOTS = "1527a91600c681e4ed576b1c5718a4c209e2a8cdaa7ee6891ee02d7f69c5178e"
# E7: 4.4/UI-R8 (c0f3659 -> 07fa27f6...) and T4 (11d99c7 -> 3e38ed04...) changed what AUTHOR and
# VERIFY send; merged into the next release at 3b46a4d. V1-BOOT through R-B1 leave it.
# E7 and the next-release roots through ed6c99a (deployed to staging 2026-10-12).
HASH_BEFORE_THE_FOUR_LANGUAGE_WIRE = "3e38ed04c3f88e900f70133cb822607a02240b7c6d976475a7c93322228a736a"
# d584f99 (first four-language commit; never deployed).
HASH_OF_THE_FIRST_FOUR_LANGUAGE_COMMIT = "ebb2dcbd6e584809f9916b80fff05ff72d2422253386a890aab8549cde03b6ca"
# 67a5809: four-language coverage, before explicit all-four digit notation.
HASH_BEFORE_ALL_FOUR_NUMERICAL_NOTATION = "cc4d7cd305ffa813c3e14a067dad15d0fdb320eaf2259d3c6d29dfd56b58321c"
# 499ff31: lexical numeric guard before independently bound quantity evidence.
HASH_BEFORE_NUMERIC_EQUIVALENCE_EVIDENCE = "7eb341cb30c37d90c32c6d0a07c43f376498df8bc70e6e940f3fba7f398d8d36"
# 84d10aad (deployed 2026-10-13): numeric proof tasks named their texts by ID only.
HASH_BEFORE_THE_PROOF_CARRIES_ITS_PAIR = "fa9992b47ddd5c5b759ef794a92163f6208bc4d29078eafaf831a42b5d04a5a4"
# e1f42ca: the proof task carries its pair; before AUTHOR digit parity.
HASH_BEFORE_AUTHOR_DIGIT_PARITY = "96495ca1ed69f66400b8d9cb704c31788bfd084639bc232034b5772c959ba3e0"
# Wave 5 (A-04): the AUTHOR wire writes the doctor-facing review (disclosures, open requirements) in four
# languages; a checkpoint written under the previous contract must be refused, not resumed.
HASH_BEFORE_THE_FOUR_LANGUAGE_REVIEW = "db8199134b2312671ae8154e6eecd60488a47d0cefc13d8866402c7d4e881c6a"
# bdd97936 (deployed 2026-10-17, candidate 28): the dispatched assessment schema left the retrieval needs,
# the registry targeting and the safety-domain rows optional (staging job 853398da omitted all three).
HASH_BEFORE_THE_REQUIRED_ASSESSMENT_ROWS = "e602b51c361b7a0182aa51c7d2a8bce9f7762fd516455ceab37919e8fc5a8c28"
HASH_BEFORE_INFORMATION_STATE_CONTRACT = "67aa913358b42a41eb11040eeac82f3fa50e987e05503feeaf493ba790547587"
CURRENT_CONTRACT_HASH = "878b630eb160b937d7e28abcde1234aba5004330fc539423d8e4a8d1ca128b45"
SUBJECT = {"job_id": "n1-job", "patient_id": 11, "clinic_id": 3, "doctor_id": 7}


def _persisted(contract_hash: str) -> dict:
    """A checkpoint header exactly as the earlier build wrote it, with a gap entry."""
    return {
        "identity": {
            **SUBJECT,
            "policy_hash": "policy",
            "request_hash": "request",
            "contract": "candidate-checkpoint/v1",
            "contract_hash": contract_hash,
        },
        "entries": {
            "llm:assess_patient_context:a": {"state": "complete"},
            "llm:author_gap_continuation:c": {"state": "complete"},
        },
    }


def _checkpoint() -> SqlCandidateCheckpoint:
    return SqlCandidateCheckpoint(subject=dict(SUBJECT), policy_hash="policy", worker_id="w")


def test_the_contract_hash_is_pinned():
    assert candidate_contract_hash() == CURRENT_CONTRACT_HASH


def test_a_checkpoint_with_a_retired_gap_entry_still_loads_under_the_current_contract():
    document = _persisted(CURRENT_CONTRACT_HASH)
    loaded = _checkpoint()._checked(SimpleNamespace(request_hash="request"), document)
    assert loaded["identity"]["contract_hash"] == CURRENT_CONTRACT_HASH
    assert loaded["entries"] == document["entries"]


@pytest.mark.parametrize(
    "earlier",
    [
        HASH_WRITTEN_BEFORE_THE_REMOVAL, HASH_BEFORE_THE_REQUIRED_TRANSLATIONS,
        HASH_BEFORE_THE_COMBINED_RELEASE, HASH_BEFORE_THE_MEDICINE_ROOTS, HASH_BEFORE_THE_NEEDS_ROOTS,
        HASH_BEFORE_ONE_SCHEMA_PER_STAGE, HASH_BEFORE_THE_REGISTRY_ROOTS, HASH_BEFORE_THE_E7_ROOTS,
        HASH_BEFORE_THE_FOUR_LANGUAGE_WIRE, HASH_OF_THE_FIRST_FOUR_LANGUAGE_COMMIT,
        HASH_BEFORE_ALL_FOUR_NUMERICAL_NOTATION,
        HASH_BEFORE_NUMERIC_EQUIVALENCE_EVIDENCE,
        HASH_BEFORE_THE_PROOF_CARRIES_ITS_PAIR,
        HASH_BEFORE_AUTHOR_DIGIT_PARITY,
        HASH_BEFORE_THE_FOUR_LANGUAGE_REVIEW,
        HASH_BEFORE_THE_REQUIRED_ASSESSMENT_ROWS,
        HASH_BEFORE_INFORMATION_STATE_CONTRACT,
    ],
)
def test_a_checkpoint_from_before_the_prompt_change_ends_contract_changed(earlier):
    """The deliberate moves: a job persisted under the repair-promising prompts, or
    under the optional-translations AUTHOR schema that staging runs today, is not
    resumed into different prompts (it ends CONTRACT_CHANGED, retryable)."""
    with pytest.raises(CheckpointContractChanged):
        _checkpoint()._checked(SimpleNamespace(request_hash="request"), _persisted(earlier))


def test_the_contract_check_is_still_live():
    """The pin above proves something only while a different hash is refused."""
    with pytest.raises(CheckpointContractChanged):
        _checkpoint()._checked(SimpleNamespace(request_hash="request"), _persisted("0" * 64))
