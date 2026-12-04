"""Stable per-process identity for the plan-generation worker.

A job row records WHICH process is running it. That turns "is this job alive?"
from an assumption about startup timing into a fact you can query: a row is
orphaned when its owner is gone, evidenced by a stale heartbeat — not when a
different process happens to be booting.

The id is generated once per process and never changes. It deliberately embeds
the hostname and pid so a stuck job in the database points at a real container
in the logs.
"""

from __future__ import annotations

import os
import socket
import uuid

# Seconds a heartbeat may go unrefreshed before the owner is presumed dead.
# Must be comfortably larger than HEARTBEAT_INTERVAL_SECONDS so a merely slow
# beat is never mistaken for a dead process: four missed beats.
#
# SIZED BY THE SUBMISSION DEADLINE (v1188, 240 s, never renewed). At 180 s a
# process killed 60 s into a job was found only after its deadline, so expiry
# failed the job (audit 2026-10-07). Stale + one beat + one sweep is now at most
# 60 s, and the requeued job is claimed at once: it resumes from its checkpoint
# or, past its last useful resume, is delivered as the JOB_LIMIT draft.
HEARTBEAT_STALE_SECONDS = 40

# How often a running job refreshes its heartbeat.
HEARTBEAT_INTERVAL_SECONDS = 10

_WORKER_ID: str | None = None


def get_worker_id() -> str:
    """Return this process's worker id, generating it on first use."""
    global _WORKER_ID
    if _WORKER_ID is None:
        host = (socket.gethostname() or "unknown")[:24]
        _WORKER_ID = f"{host}:{os.getpid()}:{uuid.uuid4().hex[:8]}"
    return _WORKER_ID
