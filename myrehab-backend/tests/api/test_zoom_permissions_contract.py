def test_teleconsult_host_permissions_respect_recording_consent() -> None:
    from app.api.endpoints.teleconsult import _build_teleconsult_zoom_permissions

    with_consent = _build_teleconsult_zoom_permissions(is_host=True, recording_consent=True)
    without_consent = _build_teleconsult_zoom_permissions(is_host=True, recording_consent=False)

    assert with_consent["can_use_microphone"] is True
    assert with_consent["can_use_camera"] is True
    assert with_consent["can_share_screen"] is True
    assert with_consent["can_record"] is True
    assert without_consent["can_record"] is False


def test_teleconsult_participant_permissions_are_restricted() -> None:
    from app.api.endpoints.teleconsult import _build_teleconsult_zoom_permissions

    permissions = _build_teleconsult_zoom_permissions(is_host=False, recording_consent=True)

    assert permissions["can_use_microphone"] is True
    assert permissions["can_use_camera"] is True
    assert permissions["can_share_screen"] is False
    assert permissions["can_record"] is False


def test_mdt_permissions_host_vs_participant() -> None:
    from app.api.endpoints.mdt import _build_mdt_zoom_permissions

    host = _build_mdt_zoom_permissions(is_host=True)
    participant = _build_mdt_zoom_permissions(is_host=False)

    assert host["can_use_microphone"] is True
    assert host["can_use_camera"] is True
    assert host["can_share_screen"] is True
    assert host["can_record"] is True

    assert participant["can_use_microphone"] is True
    assert participant["can_use_camera"] is True
    assert participant["can_share_screen"] is True
    assert participant["can_record"] is False

