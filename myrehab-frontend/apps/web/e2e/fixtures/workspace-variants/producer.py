"""Synthetic workspace records through real signed GET/Edit/media owners."""
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
import uuid

from sqlalchemy import text
from tests.independence.test_export_legacy_owner_variants import client, capture_get, current_result, editable_copy, put

INPUT = Path('/audit/tests/independence/workspace-owner-inputs.json')
VIDEO = Path('/audit/tests/independence/workspace-demonstration.webm')

def test_export_workspace_whole_variants(client, monkeypatch):
    from app.db.database import SessionLocal
    from app.features.plan_generation.domain.entities import GeneratedPlan
    source = json.loads(INPUT.read_text(encoding='utf-8'))
    assert source['synthetic']
    variants = {}
    for name in ('workspace', 'locations'):
        job = deepcopy(source['job'])
        job['job_id'] = uuid.uuid4().hex
        job['edit_count'] = 0
        body = deepcopy(job['result'])
        for key, value in source['completions'].items():
            put(body, key, value)
        body['plan_metadata']['post_discharge_cap_weeks'] = 0
        if name == 'locations':
            body['findings'] = deepcopy(source['location_findings'])
        GeneratedPlan.model_validate(body)
        read = capture_get(client, current_result(body), job, suffix='current')
        assert read['review']['revision'] == 0
        assert read['result']['phases'][0]['exercises'][0]['name'] == read['result']['phases'][0]['exercises'][1]['name']
        variants[name] = {'job': read}
        if name == 'workspace':
            edited = editable_copy(read['result'])
            edited['phases'][0]['exercises'][1]['sets'] = 4
            # The real dose form sends every editable field, including explicit
            # empty values for absent optional source fields. Preserve given data.
            row = edited['phases'][0]['exercises'][1]
            for field in ('duration_minutes', 'hold_seconds', 'rest_seconds', 'stop_if_pain_exceeds'):
                row.setdefault(field, None)
            for field in ('notes', 'intensity', 'progression', 'regression', 'laterality', 'assistance_level',
                          'weight_bearing', 'instructions', 'monitoring', 'contraindications', 'precautions'):
                row.setdefault(field, '')
            request = {'edited_result': edited, 'edited_language': 'en', 'expected_edit_count': 0,
                       'expected_master_revision': read['result']['__meta']['presentation']['master_revision']}
            reply = client.post('/api/plans/jobs/' + read['job_id'] + '/edit', json=request)
            assert reply.status_code == 200, reply.text
            reopened = client.get('/api/plans/jobs/' + read['job_id']).json()
            assert reopened['edit_count'] == 1 and reopened['review']['revision'] == 1
            assert reopened['result']['phases'][0]['exercises'][0]['sets'] == read['result']['phases'][0]['exercises'][0]['sets']
            assert reopened['result']['phases'][0]['exercises'][1]['sets'] == 4
            variants[name].update(edit_request=request, edit_response={'status': 200, 'body': reply.json()}, edited_job=reopened)

    # A separate current record traverses the actual media permission/import/
    # inspection/confirmation owners. Only the remote downloader is replaced.
    job = deepcopy(source['job']); job.update(job_id=uuid.uuid4().hex, edit_count=0)
    body = deepcopy(job['result'])
    for key, value in source['completions'].items():
        put(body, key, value)
    body['plan_metadata']['post_discharge_cap_weeks'] = 0
    read = capture_get(client, current_result(body), job, suffix='current')
    from app.main import app
    from app.api.deps import get_current_user, require_verified_doctor
    from tests.support import issue_session_token
    from app.models.user_session import UserSession
    from app.core.config import settings
    with SessionLocal() as db:
        from app.models.doctor_clinic_membership import DoctorClinicMembership
        db.add(DoctorClinicMembership(doctor_user_id=7, clinic_id=11, status='active', is_primary_membership=True))
        token = issue_session_token(db, user_id=7, role='doctor', clinic_id=11)
        db.commit()
        session_id = db.query(UserSession.id).filter_by(user_id=7).order_by(UserSession.id.desc()).first()[0]
    client.cookies.set(settings.COOKIE_NAME_ACCESS, token)
    from app.core.auth_cookies import issue_csrf_token
    from starlette.responses import Response
    csrf = issue_csrf_token(Response())
    client.cookies.set(settings.CSRF_COOKIE_NAME, csrf)
    client.headers[settings.CSRF_HEADER_NAME] = csrf
    async def authenticated():
        from app.db.rls_session import set_current_user, set_current_clinic
        set_current_user(7); set_current_clinic(11)
        return SimpleNamespace(id=7, role='doctor', is_active=True, is_verified=True, is_verified_doctor=True, current_session_id=session_id)
    app.dependency_overrides[get_current_user] = authenticated
    app.dependency_overrides[require_verified_doctor()] = authenticated
    from tests.unit.media_permission_fixture import grant_media_url
    from app.features.plan_generation.infrastructure.media_ingestion import ImportedMedia
    content = VIDEO.read_bytes()
    url = 'https://videos.example.org/synthetic-demonstration.webm'
    with SessionLocal() as db:
        grant_media_url(db, url=url, content=content)
    monkeypatch.setattr('app.features.plan_generation.api.media_routes.import_video', lambda *_args, **_kwargs: ImportedMedia(content, 'video/webm'))
    base = '/api/plans/jobs/' + read['job_id']
    request = {'source_url': url, 'exercise_path': 'phases.0.exercises.1', 'expected_patient_id': 42, 'expected_edit_count': 0}
    reply = client.post(base + '/media/preview', json=request)
    assert reply.status_code == 201, reply.text
    preview = reply.json()
    confirm = {'preview_token': preview['preview_token'], 'exercise_path': request['exercise_path'], 'expected_patient_id': 42, 'expected_edit_count': 0}
    assert client.post(base + '/media/' + preview['asset_id'] + '/confirm', json=confirm).status_code == 409
    playback = client.post(base + '/media/' + preview['asset_id'] + '/playback')
    assert playback.status_code == 200, playback.text
    from app.features.plan_generation.infrastructure.media_playback import open_handle
    from app.core.security import decode_token
    from app.models.clinic import Clinic
    binding = open_handle(playback.json()['playback_path'].rsplit('/', 1)[-1])
    assert binding is not None
    payload = decode_token(token)
    assert binding.user_id == int(payload['sub']) and binding.session_id == int(payload['sid'])
    with SessionLocal() as db:
        assert db.query(Clinic).filter_by(id=binding.clinic_id, is_active=True).first() is not None
    streamed = client.get('/api' + playback.json()['playback_path'], headers={'Sec-Fetch-Site': 'same-site'})
    assert streamed.status_code == 200 and streamed.content == content
    inspected = client.post(base + '/media/' + preview['asset_id'] + '/inspect', json=confirm)
    assert inspected.status_code == 200, inspected.text
    confirmed = client.post(base + '/media/' + preview['asset_id'] + '/confirm', json=confirm)
    assert confirmed.status_code == 200, confirmed.text
    after = client.get(base).json()
    assert after['edit_count'] == 1 and after['review']['revision'] == 1
    assert after['review']['exercises'][1]['media']['state'] == 'bound'
    assert after['result']['__meta']['confirmed_media']['phases.0.exercises.1']['asset_id'] == preview['asset_id']
    variants['media'] = {'job': read, 'preview_request': request, 'preview': {'status': 201, 'body': preview},
        'playback': {'status': 200, 'body': playback.json()}, 'inspect_request': confirm,
        'inspect': {'status': 200, 'body': inspected.json()}, 'confirm_request': confirm,
        'confirm': {'status': 200, 'body': confirmed.json()}, 'confirmed_job': after,
        'confirm_before_inspect_status': 409}
    with SessionLocal() as db:
        assert db.execute(text('SELECT count(*) FROM plan_generation_calls')).scalar_one() == 0
    output = {'schema': 'uzcure-workspace-browser-exchanges/1', 'synthetic': True, 'variants': variants,
        'provenance': {'backend_commit': 'acf7f21982674812a8dd8a60ccf6678ddb635915', 'provider_calls': 0,
            'input_sha256': hashlib.sha256(INPUT.read_bytes()).hexdigest(), 'video_sha256': hashlib.sha256(content).hexdigest(),
            'producer_sha256': hashlib.sha256(Path(__file__).read_bytes()).hexdigest(), 'captured_at': datetime.now(timezone.utc).isoformat()}}
    Path('/proof-logs/workspace-browser-exchanges.json').write_text(json.dumps(output, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
