"""The assigned-patient roster preserves the recorded value without inference."""
from types import SimpleNamespace as S
from datetime import datetime, timezone
import pytest
from app.api.endpoints.doctor_patient import get_my_patients

@pytest.mark.parametrize('value', ['male','female',None,'nonbinary','not recorded'])
def test_roster_serializes_exact_recorded_gender(value):
    patient=S(id=42,user_id=43,diagnosis=None,primary_language='en',gender_identity=value)
    link=S(assigned_at=datetime.now(timezone.utc),role='primary')
    class Query:
        def join(self,*a): return self
        def outerjoin(self,*a): return self
        def filter(self,*a): return self
        def order_by(self,*a): return self
        def offset(self,*a): return self
        def limit(self,*a): return self
        def all(self): return [(link,patient,S(full_name='Fixture identity',phone=None))]
    result=get_my_patients(current_user=S(id=7),skip=0,limit=500,db=S(query=lambda *a:Query()),clinic_id=3)
    assert result[0].model_dump()['gender_as_recorded'] == value
