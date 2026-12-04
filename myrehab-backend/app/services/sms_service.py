from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx
from app.core.config import settings

logger = logging.getLogger(__name__)


class EskizSMSProvider:
    """Eskiz SMS provider implementation."""

    LOGIN_ENDPOINT = "/auth/login"
    REFRESH_ENDPOINT = "/auth/refresh"
    SEND_ENDPOINT = "/message/sms/send"
    DEFAULT_BASE_URL = "https://notify.eskiz.uz/api"
    TOKEN_TTL = timedelta(days=29)  # Eskiz token is valid for 30 days.
    TIMEOUT = httpx.Timeout(10.0, connect=5.0)

    def __init__(self) -> None:
        # Typed Settings is the single source of truth; secrets must come
        # from .env (enforced by config validators).
        self.email = (settings.ESKIZ_EMAIL or "").strip()
        self.password = (settings.ESKIZ_PASSWORD or "").strip()
        self.base_url = (settings.ESKIZ_BASE_URL or self.DEFAULT_BASE_URL).rstrip("/")
        self.callback_url = (settings.ESKIZ_CALLBACK_URL or "").strip()

        self.token: str | None = None
        self.token_expires_at: datetime | None = None

        self.last_error: str | None = None
        self.last_request_id: str | None = None

    @staticmethod
    def _safe_json(response: httpx.Response) -> dict[str, Any] | None:
        try:
            payload = response.json()
        except ValueError:
            return None
        return payload if isinstance(payload, dict) else None

    @staticmethod
    def _extract_token(payload: dict[str, Any] | None) -> str | None:
        if not payload:
            return None
        data = payload.get("data")
        if isinstance(data, dict) and isinstance(data.get("token"), str):
            return data["token"]
        if isinstance(payload.get("token"), str):
            return payload["token"]
        return None

    @staticmethod
    def _extract_request_id(payload: dict[str, Any] | None) -> str | None:
        if not payload:
            return None
        if payload.get("id") is not None:
            return str(payload["id"])
        data = payload.get("data")
        if isinstance(data, dict):
            value = data.get("id") or data.get("request_id")
            if value is not None:
                return str(value)
        return None

    @staticmethod
    def _extract_error_message(response: httpx.Response, payload: dict[str, Any] | None) -> str:
        if payload:
            for key in ("message", "error", "detail"):
                value = payload.get(key)
                if isinstance(value, str) and value.strip():
                    return value.strip()
        text = (response.text or "").strip()
        return (
            f"HTTP {response.status_code}: {text[:250]}" if text else f"HTTP {response.status_code}"
        )

    @staticmethod
    def _mask_phone(phone: str) -> str:
        digits = re.sub(r"\D", "", phone or "")
        return f"{digits[:7]}***" if digits else "***"

    @staticmethod
    def _to_eskiz_phone(phone: str) -> str:
        """
        Keep service-side processing minimal:
        normalize to digits and adapt to Eskiz format, but do not hard-validate.
        """
        digits = re.sub(r"\D", "", phone or "")
        if not digits:
            return ""
        if digits.startswith("998"):
            return digits
        if len(digits) >= 9:
            return f"998{digits[-9:]}"
        return digits

    def _configured(self) -> bool:
        return bool(self.email and self.password)

    def _token_fresh(self) -> bool:
        return bool(
            self.token
            and self.token_expires_at
            and datetime.now(timezone.utc) < self.token_expires_at
        )

    async def _request_form(
        self,
        method: str,
        endpoint: str,
        *,
        data: dict[str, str] | None = None,
        token: str | None = None,
    ) -> httpx.Response | None:
        headers: dict[str, str] = {}
        if token:
            headers["Authorization"] = f"Bearer {token}"

        multipart_data: list[tuple[str, tuple[None, str]]] | None = None
        if data:
            # Eskiz docs use form-data payloads for auth/send endpoints.
            multipart_data = [(key, (None, str(value))) for key, value in data.items()]

        try:
            async with httpx.AsyncClient(timeout=self.TIMEOUT) as client:
                return await client.request(
                    method=method,
                    url=f"{self.base_url}{endpoint}",
                    files=multipart_data,
                    headers=headers,
                )
        except httpx.RequestError as exc:
            self.last_error = f"Network error: {exc}"
            logger.error("Eskiz request failed: %s", exc)
            return None

    def _save_token(self, token: str) -> str:
        self.token = token
        self.token_expires_at = datetime.now(timezone.utc) + self.TOKEN_TTL
        return token

    async def _login(self) -> str | None:
        response = await self._request_form(
            "POST",
            self.LOGIN_ENDPOINT,
            data={"email": self.email, "password": self.password},
        )
        if response is None:
            return None

        payload = self._safe_json(response)
        if response.status_code != 200:
            self.last_error = self._extract_error_message(response, payload)
            logger.error("Eskiz auth failed: %s", self.last_error)
            return None

        token = self._extract_token(payload)
        if not token:
            self.last_error = "Eskiz auth response has no token"
            logger.error(self.last_error)
            return None
        return self._save_token(token)

    async def _refresh(self) -> str | None:
        if not self.token:
            return None

        response = await self._request_form("PATCH", self.REFRESH_ENDPOINT, token=self.token)
        if response is None:
            return None
        if response.status_code != 200:
            return None

        token = self._extract_token(self._safe_json(response))
        if not token:
            return None
        return self._save_token(token)

    async def _get_token(self, force_login: bool = False) -> str | None:
        if not force_login and self._token_fresh():
            return self.token

        if not force_login and self.token:
            refreshed = await self._refresh()
            if refreshed:
                return refreshed

        return await self._login()

    async def _send_once(
        self, token: str, phone: str, message: str, template_name: str | None = None
    ) -> tuple[bool, bool]:
        # Eskiz is not template-moderated; template_name is accepted so both
        # providers share one interface and callers need no isinstance checks.
        del template_name
        payload = {"mobile_phone": phone, "message": message, "from": settings.ESKIZ_SENDER_ID}
        if self.callback_url:
            payload["callback_url"] = self.callback_url

        response = await self._request_form("POST", self.SEND_ENDPOINT, data=payload, token=token)
        if response is None:
            return False, False
        if response.status_code in {401, 403}:
            self.last_error = "Eskiz token rejected"
            return False, True

        body = self._safe_json(response)
        self.last_request_id = self._extract_request_id(body)

        if response.status_code != 200:
            self.last_error = self._extract_error_message(response, body)
            logger.error("Eskiz SMS failed: %s", self.last_error)
            return False, False

        if body:
            status = str(body.get("status", "")).lower()
            message_text = str(body.get("message", "")).lower()
            if status in {"error", "failed", "fail"} or "error" in message_text:
                self.last_error = self._extract_error_message(response, body)
                logger.error("Eskiz SMS rejected: %s", self.last_error)
                return False, False

        return True, False

    async def send(self, phone: str, message: str, template_name: str | None = None) -> bool:
        """Send SMS via Eskiz."""
        self.last_error = None
        self.last_request_id = None

        if not self._configured():
            self.last_error = "Eskiz credentials not configured"
            logger.warning(self.last_error)
            return False

        clean_phone = self._to_eskiz_phone(phone)
        if not clean_phone:
            self.last_error = "Phone is empty"
            logger.warning("Eskiz send skipped: %s", self.last_error)
            return False

        token = await self._get_token()
        if not token:
            self.last_error = self.last_error or "Unable to authenticate with Eskiz"
            return False

        success, need_reauth = await self._send_once(token, clean_phone, message, template_name)
        if success:
            logger.info("SMS sent to %s", self._mask_phone(clean_phone))
            return True

        if need_reauth:
            token = await self._get_token(force_login=True)
            if token:
                success, _ = await self._send_once(token, clean_phone, message, template_name)
                if success:
                    logger.info("SMS sent to %s after reauth", self._mask_phone(clean_phone))
                    return True

        return False


class TextUpSMSProvider:
    """TextUp (textup.uz) SMS provider implementation.

    Two hosts: api-auth (login) and sms-api (send). JSON bodies, JWT bearer.
    Login returns accessToken + user.id; user.id is required on every send.
    Token is cached in memory and reused; on 401 the provider re-logs in once
    and retries (JWT TTL is not documented, so this is TTL-independent).
    """

    LOGIN_ENDPOINT = "/v1/login"
    SEND_ENDPOINT = "/v1/send"
    DEFAULT_AUTH_BASE_URL = "https://api-auth.textup.uz"
    DEFAULT_SMS_BASE_URL = "https://sms-api.textup.uz"
    TIMEOUT = httpx.Timeout(10.0, connect=5.0)

    def __init__(self) -> None:
        self.email = (settings.TEXTUP_EMAIL or "").strip()
        self.password = (settings.TEXTUP_PASSWORD or "").strip()
        self.auth_base_url = (settings.TEXTUP_AUTH_BASE_URL or self.DEFAULT_AUTH_BASE_URL).rstrip(
            "/"
        )
        self.sms_base_url = (settings.TEXTUP_SMS_BASE_URL or self.DEFAULT_SMS_BASE_URL).rstrip("/")
        self.nickname_id = (settings.TEXTUP_NICKNAME_ID or "").strip()
        self.user_id_override = (settings.TEXTUP_USER_ID or "").strip()
        self.template_id = (settings.TEXTUP_TEMPLATE_ID or "").strip()
        self.template_ids = self._parse_template_ids(settings.TEXTUP_TEMPLATE_IDS)

        self.token: str | None = None
        self.user_id: str | None = None

        self.last_error: str | None = None
        self.last_request_id: str | None = None

    @staticmethod
    def _safe_json(response: httpx.Response) -> dict[str, Any] | None:
        try:
            payload = response.json()
        except ValueError:
            return None
        return payload if isinstance(payload, dict) else None

    @staticmethod
    def _mask_phone(phone: str) -> str:
        digits = re.sub(r"\D", "", phone or "")
        return f"{digits[:7]}***" if digits else "***"

    @staticmethod
    def _extract_error_message(response: httpx.Response, payload: dict[str, Any] | None) -> str:
        if payload:
            for key in ("message", "error", "detail"):
                value = payload.get(key)
                if isinstance(value, str) and value.strip():
                    return value.strip()
        text = (response.text or "").strip()
        return (
            f"HTTP {response.status_code}: {text[:250]}" if text else f"HTTP {response.status_code}"
        )

    @staticmethod
    def _to_textup_phone(phone: str) -> str:
        """Normalize to E.164 with leading '+': +998XXXXXXXXX."""
        digits = re.sub(r"\D", "", phone or "")
        if not digits:
            return ""
        if digits.startswith("998"):
            core = digits
        elif len(digits) >= 9:
            core = f"998{digits[-9:]}"
        else:
            core = digits
        return f"+{core}"

    def _configured(self) -> bool:
        return bool(self.email and self.password)

    def _effective_user_id(self) -> str | None:
        return self.user_id_override or self.user_id

    async def _post_json(
        self,
        base_url: str,
        endpoint: str,
        *,
        json_body: dict[str, Any],
        token: str | None = None,
    ) -> httpx.Response | None:
        headers = {"Content-Type": "application/json"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        try:
            async with httpx.AsyncClient(timeout=self.TIMEOUT) as client:
                return await client.post(f"{base_url}{endpoint}", json=json_body, headers=headers)
        except httpx.RequestError as exc:
            self.last_error = f"Network error: {exc}"
            logger.error("TextUp request failed: %s", exc)
            return None

    async def _login(self) -> str | None:
        response = await self._post_json(
            self.auth_base_url,
            self.LOGIN_ENDPOINT,
            json_body={"email": self.email, "password": self.password},
        )
        if response is None:
            return None

        payload = self._safe_json(response)
        if response.status_code != 200:
            self.last_error = self._extract_error_message(response, payload)
            logger.error("TextUp auth failed: %s", self.last_error)
            return None

        token = payload.get("accessToken") if payload else None
        if not isinstance(token, str) or not token:
            self.last_error = "TextUp auth response has no accessToken"
            logger.error(self.last_error)
            return None

        self.token = token
        if not self.user_id_override:
            user = payload.get("user") if payload else None
            if isinstance(user, dict) and isinstance(user.get("id"), str):
                self.user_id = user["id"]
        return token

    async def _get_token(self, force_login: bool = False) -> str | None:
        if not force_login and self.token:
            return self.token
        return await self._login()

    @staticmethod
    def _parse_template_ids(raw: str | None) -> dict[str, str]:
        """Parse TEXTUP_TEMPLATE_IDS into {template_name: templateId}.

        Fails SOFT and loudly: a malformed map must not take SMS down, but it
        must not be silently ignored either — a silent empty map is how the
        original defect stayed invisible for eleven days.
        """
        text = (raw or "").strip()
        if not text:
            return {}
        try:
            parsed = json.loads(text)
        except ValueError as exc:
            logger.error(
                "TEXTUP_TEMPLATE_IDS is not valid JSON (%s); per-template ids "
                "are DISABLED and moderated sends will be rejected: %s",
                exc,
                text[:60],
            )
            return {}
        if not isinstance(parsed, dict):
            logger.error(
                "TEXTUP_TEMPLATE_IDS must be a JSON object, got %s; per-template ids are DISABLED.",
                type(parsed).__name__,
            )
            return {}
        return {
            str(k): str(v).strip() for k, v in parsed.items() if isinstance(v, str) and v.strip()
        }

    def _template_id_for(self, message: str, template_name: str | None) -> str | None:
        """The approved templateId to attach, or None.

        Resolution order:
          1. An explicit per-name id from TEXTUP_TEMPLATE_IDS — authoritative,
             because the caller knows which template it rendered.
          2. Otherwise the legacy single TEXTUP_TEMPLATE_ID, but ONLY when the
             message text actually matches the approved OTP copy.

        Returning None means "send with no id", which a moderated account
        rejects with `template validation failed(2) ... failed to check
        template`. That is a real outcome, not a fallback — see the note in
        `_send_once`.
        """
        if template_name:
            mapped = self.template_ids.get(template_name)
            if mapped:
                return mapped
        if self.template_id and self._message_matches_configured_template(message):
            return self.template_id
        return None

    def _message_matches_configured_template(self, message: str) -> bool:
        """Does this message actually fit the ONE approved template ID?

        `TEXTUP_TEMPLATE_ID` names a single approved template on a moderated
        account. Comparing against its STATIC text is the only check available:
        the provider re-derives the pattern itself, and it rejects anything that
        does not fit. The dynamic part ({otp}) is a wildcard here for the same
        reason the provider writes it as `%w+`.

        Conservative by design — an unrecognised message returns False and is
        sent WITHOUT the id, which a moderated account may still refuse. That is
        a visible, logged refusal rather than the silent 5-retry dead-letter this
        replaces, and it never claims a message is something it is not.
        """
        if not message:
            return False
        try:
            from app.services.sms_templates import SMS_TEMPLATES

            approved = SMS_TEMPLATES["register_otp"]["uz"]
        except Exception:  # noqa: BLE001 - registry missing: fail closed
            return False
        # Split on the placeholder and require every literal fragment, in order.
        parts = [p.strip() for p in approved.split("{otp}") if p.strip()]
        pos = 0
        for frag in parts:
            idx = message.find(frag, pos)
            if idx == -1:
                return False
            pos = idx + len(frag)
        return True

    async def _send_once(
        self, token: str, phone: str, message: str, template_name: str | None = None
    ) -> tuple[bool, bool]:
        user_id = self._effective_user_id()
        if not user_id:
            self.last_error = "TextUp userId unavailable (login did not return user.id)"
            return False, False

        payload: dict[str, Any] = {
            "message": message,
            "userId": user_id,
            "recipients": [phone],
        }
        resolved_template_id = self._template_id_for(message, template_name)
        if not resolved_template_id and self.template_id:
            # Say it once, loudly, instead of five silent retries into a dead
            # letter. This is the signal that was missing for eleven days.
            #
            # MEASURED 2026-08-26 — this warning is now the account_setup_link
            # story: 13 dead_letter / 5 attempts each, 0 sent, while
            # register_otp (6) and reset_password_otp (1) both sent fine. The
            # ONLY difference is that the OTP copy matches TEXTUP_TEMPLATE_ID
            # and the setup link matches nothing, so it goes out bare and the
            # moderated account refuses it with failed(2). Sending without an
            # id is NOT a working fallback on this account.
            logger.warning(
                "sms_template_mismatch — no approved templateId for template_name=%r; "
                "sending without one. A moderated TextUp account WILL reject this with "
                "'template validation failed(2): failed to check template'. Register an "
                "approved template for this message type in the provider console, then "
                "add it to TEXTUP_TEMPLATE_IDS.",
                template_name or "<unknown>",
            )
        # Moderated TextUp accounts require an approved templateId, and validate
        # that `message` matches THAT template's pattern.
        #
        # THE DEFECT THIS REMOVES — 93 dead-lettered messages, silent since
        # 2026-07-27. Measured on production:
        #
        #   status dead_letter: 148 of 156 jobs
        #   "template validation failed(1): message does not match template
        #    pattern. Expected pattern: UzCure saytiga kirish uchun tasdiqlash
        #    kodingiz %w+ Kodni hech kimga bermang."
        #   template_name = "account_setup_link"
        #
        # There is ONE configured `TEXTUP_TEMPLATE_ID`, and it was attached to
        # EVERY outgoing message. That ID belongs to the verification-code
        # template. An account-setup link ("UzCure: Akkountingiz yaratildi ...
        # parolni o'rnating: {url}") can never match a code template's pattern,
        # so every such send was rejected, retried 5 times, and dead-lettered.
        # Not a provider outage and not a bad phone number: a category error in
        # our own payload, repeated for eleven days.
        #
        # Attaching a templateId the message does not match GUARANTEES
        # rejection, so it is strictly worse than sending none. The ID is now
        # attached only when the message actually is that template.
        # A per-name id from TEXTUP_TEMPLATE_IDS wins; otherwise the legacy single
        # id is attached only when the text really is that template.
        if resolved_template_id:
            payload["templateId"] = resolved_template_id
        if self.nickname_id:
            payload["nicknameId"] = self.nickname_id

        response = await self._post_json(
            self.sms_base_url, self.SEND_ENDPOINT, json_body=payload, token=token
        )
        if response is None:
            return False, False
        if response.status_code in {401, 403}:
            self.last_error = "TextUp token rejected"
            return False, True

        body = self._safe_json(response)

        if response.status_code not in {200, 201}:
            self.last_error = self._extract_error_message(response, body)
            logger.error("TextUp SMS failed: %s", self.last_error)
            return False, False

        sms_id = body.get("smsId") if body else None
        if not sms_id:
            self.last_error = (
                self._extract_error_message(response, body) or "TextUp send returned no smsId"
            )
            logger.error("TextUp SMS unexpected response: %s", self.last_error)
            return False, False

        # smsId is documented as a UUID string; coerce defensively so a numeric
        # or UUID-typed id still counts as a delivered send (not a false failure
        # that would trigger a duplicate OTP resend).
        self.last_request_id = str(sms_id)
        return True, False

    async def send(self, phone: str, message: str, template_name: str | None = None) -> bool:
        """Send SMS via TextUp."""
        self.last_error = None
        self.last_request_id = None

        if not self._configured():
            self.last_error = "TextUp credentials not configured"
            logger.warning(self.last_error)
            return False

        clean_phone = self._to_textup_phone(phone)
        if not clean_phone:
            self.last_error = "Phone is empty"
            logger.warning("TextUp send skipped: %s", self.last_error)
            return False

        token = await self._get_token()
        if not token:
            self.last_error = self.last_error or "Unable to authenticate with TextUp"
            return False

        success, need_reauth = await self._send_once(token, clean_phone, message, template_name)
        if success:
            logger.info("SMS sent to %s", self._mask_phone(clean_phone))
            return True

        if need_reauth:
            token = await self._get_token(force_login=True)
            if token:
                success, _ = await self._send_once(token, clean_phone, message, template_name)
                if success:
                    logger.info("SMS sent to %s after reauth", self._mask_phone(clean_phone))
                    return True

        return False


class classproperty:  # noqa: N801
    """Read-only class-level property descriptor (stdlib doesn't have one)."""

    def __init__(self, func):
        self._func = func

    def __get__(self, obj, owner):
        return self._func(owner)


class SMSService:
    """Application-level SMS service.

    Template strings live in app.services.sms_templates (single source of truth).
    Class-level aliases are kept for backward compatibility with existing callers.
    """

    # ── Backward-compat class attributes (delegate to template registry) ──────
    @classproperty
    def REGISTER_OTP_TEMPLATE(cls) -> str:  # type: ignore[override]
        from app.services.sms_templates import SMS_TEMPLATES

        return SMS_TEMPLATES["register_otp"]["uz"]

    @classproperty
    def RESET_PASSWORD_OTP_TEMPLATE(cls) -> str:  # type: ignore[override]
        from app.services.sms_templates import SMS_TEMPLATES

        return SMS_TEMPLATES["reset_password_otp"]["uz"]

    @classproperty
    def ACCOUNT_SETUP_LINK_TEMPLATE(cls) -> str:  # type: ignore[override]
        from app.services.sms_templates import SMS_TEMPLATES

        return SMS_TEMPLATES["account_setup_link"]["uz"]

    @classproperty
    def PATIENT_SETUP_LINK_TEMPLATE(cls) -> str:  # type: ignore[override]
        from app.services.sms_templates import SMS_TEMPLATES

        return SMS_TEMPLATES["account_setup_link"]["uz"]

    @classproperty
    def CLINIC_ADMIN_WELCOME_TEMPLATE(cls) -> str:  # type: ignore[override]
        from app.services.sms_templates import SMS_TEMPLATES

        return SMS_TEMPLATES["clinic_admin_welcome"]["uz"]

    def __init__(self) -> None:
        self.enabled = bool(settings.SMS_ENABLED)
        self.provider = self._build_provider(settings.SMS_PROVIDER)

    @staticmethod
    def _build_provider(name: str):
        """Select the active SMS provider. Default and fallback is TextUp;
        'eskiz' keeps the dormant provider available for one-flip rollback."""
        selected = (name or "textup").strip().lower()
        if selected == "eskiz":
            return EskizSMSProvider()
        return TextUpSMSProvider()

    @staticmethod
    def _phone_preview(phone: str) -> str:
        digits = re.sub(r"\D", "", phone or "")
        return f"{digits[:7]}***" if digits else "***"

    async def send_sms(
        self, phone: str, message: str, template_name: str | None = None
    ) -> dict[str, Any]:
        """Send one SMS.

        `template_name` is the SMS_TEMPLATES key the message was rendered from.
        Passing it lets a moderated provider attach the matching approved
        templateId; omitting it falls back to text-matching, which only ever
        recognises the OTP copy.
        """
        if not self.enabled:
            logger.info("[SMS] SMS_ENABLED=false, skipping real send")
            return {"success": True, "provider": "disabled", "phone": self._phone_preview(phone)}

        provider_name = self.provider.__class__.__name__
        try:
            success = await self.provider.send(phone, message, template_name)
        except Exception as exc:
            logger.error("%s failed: %s", provider_name, exc)
            return {"success": False, "provider": provider_name, "error": str(exc)}

        request_id = self.provider.last_request_id
        if success:
            result: dict[str, Any] = {
                "success": True,
                "provider": provider_name,
                "phone": self._phone_preview(phone),
            }
            if request_id:
                result["request_id"] = request_id
            return result

        result = {
            "success": False,
            "provider": provider_name,
            "error": self.provider.last_error or "SMS provider failed",
        }
        if request_id:
            result["request_id"] = request_id
        return result

    # ── Convenience send methods (used by auth OTP flow via BackgroundTasks) ──

    @classmethod
    def _register_otp_message(cls, otp: str) -> str:
        from app.services.sms_templates import render_sms

        return render_sms("register_otp", {"otp": otp})

    @classmethod
    def _reset_password_otp_message(cls, otp: str) -> str:
        from app.services.sms_templates import render_sms

        return render_sms("reset_password_otp", {"otp": otp})

    @classmethod
    def register_otp_message(cls, otp: str) -> str:
        return cls._register_otp_message(otp)

    @classmethod
    def reset_password_otp_message(cls, otp: str) -> str:
        return cls._reset_password_otp_message(otp)

    @classmethod
    def clinic_admin_welcome_message(cls, phone: str, temporary_password: str) -> str:
        from app.services.sms_templates import render_sms

        return render_sms("clinic_admin_welcome", {"phone": phone, "password": temporary_password})

    async def send_register_otp(self, phone: str, otp: str) -> dict[str, Any]:
        return await self.send_sms(phone, self.register_otp_message(otp), "register_otp")

    async def send_reset_password_otp(self, phone: str, otp: str) -> dict[str, Any]:
        return await self.send_sms(
            phone, self.reset_password_otp_message(otp), "reset_password_otp"
        )

    async def send_otp(self, phone: str, otp: str) -> dict[str, Any]:
        return await self.send_register_otp(phone, otp)

    async def send_account_setup_link(self, phone: str, setup_url: str) -> dict[str, Any]:
        from app.services.sms_templates import render_sms

        return await self.send_sms(
            phone, render_sms("account_setup_link", {"url": setup_url}), "account_setup_link"
        )

    async def send_patient_setup_link(self, phone: str, setup_url: str) -> dict[str, Any]:
        return await self.send_account_setup_link(phone, setup_url)

    async def send_alert(self, phone: str, patient_name: str, alert_type: str) -> dict[str, Any]:
        message = f"UzCure Alert: {patient_name} - {alert_type}. Please check the app."
        return await self.send_sms(phone, message)

    async def send_reminder(self, phone: str, patient_name: str) -> dict[str, Any]:
        message = (
            f"Hi {patient_name}! Time for your rehabilitation exercises. Open UzCure app to start."
        )
        return await self.send_sms(phone, message)


sms_service = SMSService()
