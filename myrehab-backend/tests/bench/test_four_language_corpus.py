"""Gate 10: the complex case in English, Russian, Uzbek Latin and Uzbek Cyrillic.

The bench's 24 cases feed English text only (review-tests-deploy §6). These are
the committed complex-corpus files, 630-850 words each, with fully Cyrillic ru
and uz-cyrl text: the INPUT is in the language named, not only the output.

Two levels. The bench level runs the candidate pipeline offline on each file and
asserts the three-call shape. The job level runs each file as a real generation
on a gate server and asserts C10 on every job.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

# Not `tests.bench.env`: tests/conftest.py already sets this process's
# environment, and that module's DB_SSLMODE=require default would make the job
# half's own engine demand TLS from the gate PostgreSQL, which serves none.
from tests.bench import candidate
from tests.gates._stack import (
    C1_STAGES,
    CORPUS,
    REPO,
    Server,
    assert_c10_clean,
    requires_gate_postgres,
    seed_doctors,
    submit_ok,
    wait_terminal,
)

FILES = sorted(CORPUS.glob("case*.md"))
LANGS = ("en", "ru", "uz", "uz-cyrl")
LOGICAL = (
    "assess_patient_context",
    "author_grounded_rehabilitation_plan",
    "verify_complete_artifact",
)
# Each corpus file opens with a patient-label line that admission refuses until the
# doctor decides it. These gates measure call shape and job condition, so they take
# the legacy-compatibility decision (main's content); source preservation is
# asserted in tests/bench/test_corpus_source_preservation.py.
LABEL_LINES = "withhold"
_CYRILLIC = re.compile(r"[\u0400-\u04FF]")
_LETTER = re.compile(r"[^\W\d_]")


def cyrillic_share(text: str) -> float:
    letters = _LETTER.findall(text)
    return sum(1 for letter in letters if _CYRILLIC.match(letter)) / max(1, len(letters))


def script_matches(language: str, text: str) -> bool:
    """ru and uz-cyrl input is mostly Cyrillic; en and uz (Latin) input almost none."""
    share = cyrillic_share(text)
    return share >= 0.5 if language in {"ru", "uz-cyrl"} else share <= 0.05


def test_the_corpus_is_four_cases_in_four_languages() -> None:
    assert [path.name for path in FILES] == sorted(
        f"case{n}.{lang}.md" for n in range(1, 5) for lang in LANGS
    )


def test_the_script_check_rejects_english_text_labelled_russian() -> None:
    english = (CORPUS / "case1.en.md").read_text(encoding="utf-8")
    russian = (CORPUS / "case1.ru.md").read_text(encoding="utf-8")
    assert script_matches("en", english) and not script_matches("ru", english)
    assert script_matches("ru", russian) and not script_matches("uz", russian)


@pytest.mark.parametrize("path", FILES, ids=lambda path: path.stem)
async def test_each_file_is_three_logical_calls_in_its_own_script(path: Path) -> None:
    language = path.stem.split(".", 1)[1]
    case_text = path.read_text(encoding="utf-8")
    assert script_matches(language, case_text), (
        f"{path.name}: cyrillic share {cyrillic_share(case_text):.2f}"
    )
    # Legacy compatibility: this asserts the call shape, not what the calls carry;
    # tests/bench/test_corpus_source_preservation.py asserts the released content.
    run = await candidate.run_case(
        case_id=path.stem, case_text=case_text, language=language, label_lines=LABEL_LINES
    )
    assert run.failure is None, run.failure
    assert run.logical_stages == LOGICAL
    assert set(run.per_stage) <= C1_STAGES, run.per_stage
    assert run.physical_calls <= 4, run.per_stage


def test_the_job_half_starts_servers_only_when_the_release_gates_opt_in() -> None:
    """An ordinary PostgreSQL leg sets TEST_DATABASE_URL too; only the release
    runner's RUN_RELEASE_GATES=1 may start uvicorn and sixteen jobs. Read in a
    child process, because the marker is decided at import."""
    probe = (
        "from tests.gates._stack import requires_gate_postgres as m; "
        "print(m.mark.args[0], m.mark.kwargs['reason'])"
    )
    env = {key: value for key, value in os.environ.items() if key != "RUN_RELEASE_GATES"}
    env["TEST_DATABASE_URL"] = "postgresql://postgres@127.0.0.1:9/myrehab_test"
    for opt_in, skipped in (({}, "True"), ({"RUN_RELEASE_GATES": "1"}, "False")):
        out = subprocess.run(
            [sys.executable, "-c", probe],
            cwd=REPO,
            env={**env, **opt_in},
            capture_output=True,
            text=True,
            check=True,
        ).stdout
        assert out.split(" ", 1)[0] == skipped, out
        assert "TEST_DATABASE_URL" in out and "RUN_RELEASE_GATES=1" in out, out


@requires_gate_postgres
def test_each_file_is_a_real_generation_with_a_clean_condition(tmp_path: Path) -> None:
    [doctor] = seed_doctors([(1, 70_001, len(FILES))])
    with Server(tmp_path / "server.log") as server:
        jobs = {}
        for path, patient_id in zip(FILES, doctor.patient_ids):
            language = path.stem.split(".", 1)[1]
            jobs[path.stem] = submit_ok(
                server.base,
                doctor,
                patient_id,
                path.read_text(encoding="utf-8"),
                language,
                label_lines=LABEL_LINES,
            )
        for stem, job_id in jobs.items():
            record = wait_terminal(server.base, doctor, job_id)
            assert record["status"] == "succeeded", (
                f"{stem}: {record['status']} {record.get('error_code')}"
            )
            assert_c10_clean(job_id)
