"""A process that never received a submission still needs a watchdog.

`start_job_dispatcher()` had exactly one caller -- `schedule_job` -- and the
periodic stuck-job sweep runs inside the dispatcher loop. On a clean deploy,
startup recovery finds no orphans, nothing is scheduled, and every gunicorn
worker boots with no watchdog at all.

A `running` row whose owner died is then reachable only by `reap_if_stale`,
which fires solely when the owning doctor polls that one job. A doctor who
navigated away left the job swept by nothing until the next deploy.
"""

from __future__ import annotations

import inspect

from tests.support import code_only

# The comments explaining this defect necessarily QUOTE `start_job_dispatcher()`,
# so a raw source search matches the explanation instead of the call -- which is
# exactly how three earlier tests in this repo were fooled. This one was too, on
# its first run.


def test_boot_arms_the_dispatcher_without_waiting_for_a_submission():
    import app.main as main

    src = code_only(inspect.getsource(main.lifespan))
    assert "start_job_dispatcher()" in src, (
        "no dispatcher at boot means no periodic stuck-job sweep in this process"
    )

    # It must NOT be conditional on recovery having found something.
    i = src.index("start_job_dispatcher()")
    preceding = src[max(0, i - 900) : i]
    assert "if _rec" not in preceding and "if len(_rec" not in preceding, (
        "arming the watchdog only when orphans already exist defeats its purpose"
    )


def test_a_failed_dispatcher_start_does_not_block_boot():
    import app.main as main

    src = code_only(inspect.getsource(main.lifespan))
    i = src.index("start_job_dispatcher()")
    following = src[i : i + 400]
    assert "except" in following, "a dispatcher failure must not take the API down"


def test_shutdown_stops_the_dispatcher_before_it_drains_jobs():
    """A live dispatcher would claim queued work while in-flight jobs are
    cancelled and released for the next process."""
    import app.main as main

    src = code_only(inspect.getsource(main.lifespan))
    stop = src.index("stop_job_dispatcher()")
    assert stop < src.index("_task.cancel()")
    assert stop < src.index("release_jobs_for_shutdown(")


def test_the_sweep_is_started_with_the_dispatcher():
    """Premise of this whole test file: arming the dispatcher arms the sweep."""
    from app.features.plan_generation.jobs import worker

    assert "_sweep_loop()" in code_only(inspect.getsource(worker.start_job_dispatcher))
