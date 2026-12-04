from datetime import datetime, timedelta, timezone
import pytest
from app.features.plan_generation.infrastructure.stage_timeline import stage_timeline_from_rows
T0=datetime(2026,10,7,tzinfo=timezone.utc)
def call(i,start,end,latency):
    return (i,'verify_complete_artifact',None if start is None else T0+timedelta(seconds=start),None if end is None else T0+timedelta(seconds=end),latency,'completed' if end is not None else 'pending')
@pytest.mark.parametrize('rows,wall,provider',[
    ([call(1,0,34.7,34700),call(2,1,27.7,26700)],34.7,61.4),
    ([call(1,0,20,20000),call(2,25,39,14000)],34.0,34.0),
    ([call(1,0,200,97500)],200.0,97.5),
])
def test_wall_time_is_interval_union_not_summed_provider_work(rows,wall,provider):
    row=stage_timeline_from_rows(rows,job_status='succeeded')[0]
    assert row.get('wall_seconds')==wall
    assert row['seconds']==provider
@pytest.mark.parametrize('rows',[ [call(1,None,20,19000)], [call(1,0,None,None)] ])
def test_missing_boundaries_never_claim_measured_wall_duration(rows):
    assert stage_timeline_from_rows(rows,job_status='running')[0].get('wall_seconds') is None
