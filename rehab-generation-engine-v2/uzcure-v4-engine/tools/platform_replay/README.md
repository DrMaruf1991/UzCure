# Platform replay (compact_v4)

Runs the platform's REAL candidate pipeline (the engine commit deployed on preview) offline on a v4 platform-mode
result: the provider answers with `uzcure_v4.platform` adapters; registry and evidence are fakes built from the v4
result. No network (`docker run --network none`), no paid call, nothing written outside the mounted `out/`.

Server layout (`~/uzcure-v4-preview/study`): `engine/` (checkout of the deployed engine commit), `v4/uzcure_v4`,
`harness/` (this folder), `exercises.jsonl`, `replay.env` (policy bundle + flags copied from the preview API
container; never printed), the v4 job JSON and the case text. See notes/v4-integration-study.md, 2c.
`pytest/` is an import-time stand-in so `tests/conftest.py` sets its hermetic settings (no test runs).
