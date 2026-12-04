"""Real HTTP endpoint locale selection; query double isolates text rendering from storage.
No delivery or RLS claim: recipient/clinic enforcement has separate integration tests.
"""
from datetime import datetime, timezone
from types import SimpleNamespace
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from app.db.database import get_db
from app.api.deps import get_current_clinic_id
from app.services.notification_templates import render

class Query:
    def __init__(self, row, scalar=1): self.row,self.value=row,scalar
    def filter(self,*a): return self
    def order_by(self,*a): return self
    def offset(self,*a): return self
    def limit(self,*a): return self
    def count(self): return 1
    def scalar(self): return self.value
    def all(self): return [self.row]
class Database:
    def __init__(self,row): self.row=row
    def query(self,model): return Query(self.row,'ru' if 'preferred_language' in str(model) else 1)

@pytest.mark.parametrize('audience',['doctor','patient'])
@pytest.mark.parametrize('locale',['en','ru','uz','uz-Cyrl','uz-cyrl'])
def test_http_notification_override_preserves_requested_script(audience,locale):
    from app.api.endpoints import doctor_notifications as doctor, patient_notifications as patient
    module=doctor if audience=='doctor' else patient
    key='plan_pending_ai_approval' if audience=='doctor' else 'task_reminder'
    params={'patient_name':'CASE-42'}
    row=SimpleNamespace(id=1,title='Stored English fallback',body='Stored body',notification_type=key,template_key=key,template_params=params,priority='normal',read_at=None,created_at=datetime.now(timezone.utc),deep_link=None,category=None,actionability=None,patient_id=42,reference_type=None,reference_id=None,status='pending')
    app=FastAPI();app.include_router(module.router)
    app.dependency_overrides[get_db]=lambda:Database(row)
    app.dependency_overrides[get_current_clinic_id]=lambda:1
    route=next(r for r in module.router.routes if getattr(r,'path',None)==f'/{audience}/notifications' and 'GET' in r.methods)
    for dep in route.dependant.dependencies:
        if dep.name in ('current_user','token_data'):app.dependency_overrides[dep.call]=lambda:SimpleNamespace(id=101,role=audience)
    with TestClient(app) as client:
        response=client.get(f'/{audience}/notifications',params={'lang':locale})
    assert response.status_code==200,response.text
    item=response.json()['notifications'][0]
    assert (item['title'],item['message'])==render(key,locale,params)
    assert item['template_params']==params
