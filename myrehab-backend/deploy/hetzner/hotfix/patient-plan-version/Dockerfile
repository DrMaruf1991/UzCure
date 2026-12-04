# The Patient 360 hotfix as a layer on top of an exact production image, so the
# migration moves what production runs and fixes one field, nothing else.
#   docker build --build-arg BASE=myrehab-api:32188c5 -t myrehab-api:32188c5-p360 .
ARG BASE
FROM ${BASE}
USER root
COPY patch.py /tmp/patch.py
RUN python /tmp/patch.py /app/app/schemas/plan.py \
 && rm /tmp/patch.py \
 && chown appuser:appuser /app/app/schemas/plan.py \
 && python -c "from app.schemas.plan import PatientPlanItem as P; import json; assert P.model_validate({'plan_id': 1, 'version_number': 1.1}).version_number == 1.1; assert json.loads(P.model_validate({'plan_id': 1, 'version_number': 1.0}).model_dump_json())['version_number'] == 1; print('PatientPlanItem accepts 1.1 and keeps 1.0 an integer')"
LABEL com.uzcure.hotfix="patient-plan-version (main ffae0725)"
USER appuser
