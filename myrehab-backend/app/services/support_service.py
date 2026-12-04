"""Minimal support chat service used by support API endpoints."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional
from sqlalchemy.orm import Session

from app.models.support import SupportConversation, SupportMessage
from app.models.user import User

# Roles handed a clinic's support queue rather than only their own threads.
# These are the two staff roles that already carry clinic-wide authority
# elsewhere in the product; every other role, patient included, keeps the
# old scoping and sees exactly its own conversations.
SUPPORT_STAFF_ROLES = frozenset({"admin", "clinic_admin"})



# The support assistant's own purpose. Functional product copy: it answers how
# to use the application and sends clinical questions to the care team.
SUPPORT_INSTRUCTION = (
    "You are the UzCure in-app support assistant. Help with using the UzCure "
    "application: accounts, screens, settings and technical problems. Do not give "
    "medical advice, interpret symptoms or comment on a treatment plan; direct any "
    "clinical question to the user's care team. Reply in the user's language."
)

class SupportService:
    def __init__(self, db: Session, llm_router: Optional[object] = None):
        self.db = db
        self.llm_router = llm_router

    def get_or_create_conversation(self, user_id: int, clinic_id: int) -> SupportConversation:
        conversation = (
            self.db.query(SupportConversation)
            .filter(
                SupportConversation.user_id == user_id,
                SupportConversation.clinic_id == clinic_id,
                SupportConversation.status == "active",
            )
            .first()
        )
        if conversation:
            return conversation

        conversation = SupportConversation(user_id=user_id, clinic_id=clinic_id, status="active")
        self.db.add(conversation)
        self.db.commit()
        self.db.refresh(conversation)
        return conversation

    def conversations_visible_to(self, user: User, clinic_id: int):
        """THE one definition of what a caller may see, for all three routes.

        A patient sees their own threads. Clinic staff see the clinic's queue,
        which is the whole point of this method existing: a report the app told
        the patient was "routed to support" was readable by exactly one person,
        its author, so it reached support in name only.

        Returns a QUERY rather than rows, so the single-conversation routes add
        an id filter on top of this rule instead of restating it. They restated
        it before -- as `user_id == current_user.id` with no clinic predicate at
        all -- and two copies of an authorization rule is one copy too many.

        The clinic filter applies to everybody, staff included, and is applied
        first. Widening staff from "my threads" to "my clinic's queue" is
        precisely the change that leaks another clinic's reports the day that
        predicate goes missing.
        """
        query = self.db.query(SupportConversation).filter(
            SupportConversation.clinic_id == clinic_id
        )
        if user.role not in SUPPORT_STAFF_ROLES:
            query = query.filter(SupportConversation.user_id == user.id)
        return query.order_by(
            SupportConversation.updated_at.desc(), SupportConversation.id.desc()
        )

    def add_user_message(self, conversation_id: int, content: str) -> SupportMessage:
        return self._add_message(
            conversation_id=conversation_id, sender_role="user", content=content
        )

    def add_ai_message(self, conversation_id: int, content: str) -> SupportMessage:
        return self._add_message(conversation_id=conversation_id, sender_role="ai", content=content)

    def _add_message(self, conversation_id: int, sender_role: str, content: str) -> SupportMessage:
        message = SupportMessage(
            conversation_id=conversation_id,
            sender_role=sender_role,
            content=content.strip(),
        )
        self.db.add(message)

        conversation = self.db.query(SupportConversation).get(conversation_id)
        if conversation:
            conversation.updated_at = datetime.now(timezone.utc)

        self.db.commit()
        self.db.refresh(message)
        return message

    def build_context(self, conversation: SupportConversation, user: User) -> str:
        history = (
            self.db.query(SupportMessage)
            .filter(SupportMessage.conversation_id == conversation.id)
            .order_by(SupportMessage.created_at.desc())
            .limit(20)
            .all()
        )

        lines = [
            f"User role: {getattr(user, 'role', 'unknown')}",
            f"User full name: {getattr(user, 'full_name', 'patient')}",
            "Conversation history:",
        ]

        for msg in reversed(history):
            sender = "AI" if getattr(msg, "sender_role", "") == "ai" else "User"
            lines.append(f"{sender}: {getattr(msg, 'content', '')}")

        return "\n".join(lines)

    async def get_ai_response(
        self,
        content: str,
        conversation: SupportConversation,
        user: User,
    ) -> str:
        cleaned = content.strip()
        if self.llm_router:
            context = self.build_context(conversation, user)
            try:
                response = await self.llm_router.generate_subtask(
                    prompt=f"{context}\n\nUser: {cleaned}\nAI:",
                    system_instruction=SUPPORT_INSTRUCTION,
                )
                if getattr(response, "success", False):
                    return str(getattr(response, "content", "")).strip()
            except Exception:
                pass
            return "I’m having trouble connecting to AI right now. Please try again in a moment."

        return (
            "Qabul qilindi. Savolingiz support tizimiga yozildi: "
            f'"{cleaned[:400]}". Iltimos, klinik tavsiyalar uchun shifokoringiz bilan tasdiqlang.'
        )

    def resolve_conversation(self, conversation_id: int) -> bool:
        conversation = self.db.query(SupportConversation).get(conversation_id)
        if not conversation:
            return False
        conversation.status = "resolved"
        conversation.resolved_at = datetime.now(timezone.utc)
        conversation.updated_at = datetime.now(timezone.utc)
        self.db.commit()
        return True
