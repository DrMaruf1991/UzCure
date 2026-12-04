"""One definition of "unread" for a chat message (NOTIF-001).

A chat message is unread in two places at once: `messages.read_at`, which the
conversation view stamps, and the `Notification` row that was written so the
recipient learned about it at all (`reference_type="message"`,
`reference_id=<message id>`). Those two answers were maintained
independently — the conversation GET stamped the message and left the
notification alone — so a doctor who had just read a thread still saw it
counted as waiting work on `/doctor/today`, and a patient who had read their
doctor's message still carried the bell badge for it.

Every path that marks messages read calls `mark_message_notifications_read`,
so the second answer can never be forgotten again. There is deliberately no
"resolve" or "acknowledge" here: reading a message is reading, and
acknowledging a clinical item is an act the clinician performs. Marking a row
resolved because someone opened a chat would be the system claiming a
decision the human never made.

Two properties this helper had to be corrected for (external review round 2):

**It synchronizes the whole page the caller read, not only what it flipped.**
Passing just the newly-flipped ids meant a message already stamped read with
an unread notification stayed unread for ever — no later read repaired it, and
no migration existed to. The read is the moment the truth is known, so it is
the moment the mismatch is settled.

**It does not commit, and it does not swallow.** It ran in a transaction of its
own after the message commit and logged its own failures, so a 200 response
could leave exactly half the transition on disk — permanently, because the next
read saw an already-read message and never retried. Callers now mark the
messages and cascade inside ONE transaction and commit once, so the pair lands
or neither does.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Iterable, List

from sqlalchemy.orm import Session

from app.models.notification import Notification

# The notification types a chat message can produce. Both directions are
# listed because both sides read their own thread: `doctor_message` reaches
# the doctor, `doctor_message_to_patient` reaches the patient.
#
# The query below matches on these AS WELL AS on the reference pair. Today the
# chat emits are the only writers of `reference_type="message"`, so the two
# predicates agree; naming the types keeps this helper from clearing some
# future notification that merely points at a message id without being one.
MESSAGE_EVENT_TYPES = ("doctor_message", "doctor_message_to_patient")

MESSAGE_REFERENCE_TYPE = "message"


def mark_message_notifications_read(
    db: Session,
    *,
    user_id: int,
    message_ids: Iterable[int],
) -> int:
    """Mark this user's notifications for `message_ids` read. Returns the count.

    Pass EVERY incoming message the caller actually read — not only the ones
    whose `read_at` this request set. Rows already stamped read are exactly the
    ones carrying a stale unread notification, and re-reading the conversation
    is the only occasion on which anything is in a position to repair them.

    Scoped to `user_id` on purpose: a doctor reading their copy of a thread
    must not clear the patient's badge for the same conversation. The caller is
    responsible for having authorized the ids — every caller selects them from
    a conversation it has already resolved for this user.

    Does NOT commit, and does not catch: the caller commits the message marks
    and this cascade together, so a failure here rolls back both and the retry
    redoes the whole transition rather than leaving half of it written.
    """
    ids: List[int] = [int(m) for m in message_ids if m is not None]
    if not ids:
        return 0
    updated = (
        db.query(Notification)
        .filter(
            Notification.user_id == user_id,
            Notification.notification_type.in_(MESSAGE_EVENT_TYPES),
            Notification.reference_type == MESSAGE_REFERENCE_TYPE,
            Notification.reference_id.in_(ids),
            Notification.read_at.is_(None),
        )
        .update(
            {"read_at": datetime.now(timezone.utc), "status": "read"},
            synchronize_session=False,
        )
    )
    return int(updated or 0)
