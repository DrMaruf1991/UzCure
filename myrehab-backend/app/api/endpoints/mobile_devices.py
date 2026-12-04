"""Device-token registration at the path the shipped handset actually calls.

The Android build (`com.uzcure.mobile`, mobile FCM spec v1.0 §4) has
`POST /api/notifications/devices/` and `DELETE /api/notifications/devices/`
compiled in — trailing slash included, no role segment — and sends `platform`
as `"android"` / `"ios"`. The reviewed endpoints are
`/api/{patient,doctor}/notifications/device`, singular and role-prefixed, and
`register_push_token` accepts only `"fcm"` / `"apns"`. So a real handset gets a
404, and would get a 422 on the vocabulary even if the path matched. The mobile
app is built with `redirect_slashes=False`, so the trailing slash is not
negotiable either.

That is the entire reason no push has ever reached a device: nothing stores a
token, so every send takes the `no_push_token` skip branch.

This is an alias, not a second implementation. It maps the wire vocabulary onto
the existing `register_push_token` / `clear_push_token` and returns the
`{"success": true}` / `204` shapes §4.1-4.2 specify. One route serves both
apps: a token belongs to a user, not to a role.
"""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, get_user_id_as_int
from app.db.database import get_db
from app.services.push_tokens import clear_push_token, register_push_token

router = APIRouter(prefix="/notifications", tags=["Patient App"])

# The handset speaks in operating systems, the service in push providers.
# Unknown values are NOT coerced: silently filing an iOS token as `fcm` would
# store a token that can never deliver, and the failure would surface months
# later as "push stopped working" with nothing in the logs.
_PLATFORM_ALIASES = {
    "android": "fcm",
    "ios": "apns",
    "fcm": "fcm",
    "apns": "apns",
}


class DeviceTokenIn(BaseModel):
    token: str
    # §4.1 sends this; §4.2 omits it. Android is the only shipped build.
    platform: str = "android"


class DeviceTokenOut(BaseModel):
    success: bool


@router.post("/devices/", response_model=DeviceTokenOut)
def register_device(
    payload: DeviceTokenIn,
    current_user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Store this handset's FCM token against the caller.

    Called after login, on every app start, and whenever FCM rotates the
    token — all three land here, and re-registering the same token is a no-op
    beyond refreshing ownership.
    """
    user_id = get_user_id_as_int(current_user)
    platform = _PLATFORM_ALIASES.get(payload.platform.strip().lower(), payload.platform)
    register_push_token(db, user_id, payload.token, platform)
    return DeviceTokenOut(success=True)


@router.delete("/devices/", status_code=204)
def unregister_device(
    payload: Optional[DeviceTokenIn] = None,
    current_user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Detach the token on logout.

    The body is optional on purpose: §4.2 notes that some HTTP stacks drop a
    DELETE body, and a logout that fails to unregister leaves the next person
    holding this handset receiving the previous patient's notifications. We
    hold one token per user, so clearing by caller is exact — the token in the
    body would only ever name the row we are already deleting.
    """
    clear_push_token(db, get_user_id_as_int(current_user))
    return Response(status_code=204)
