"""Application services.

S9c (P2, 2026-10-11): this package re-exported a second, Python exercise registry
(app/services/registries/*, 57,279 lines, through registry_compat / registry_index /
video_registry / exercise_linker / ai_exercise_constraint) and loaded it on every
`app.services` import. The internal exercise registry is the database registry
(exercise_library, provisioned from the reviewed catalogue by
app/scripts/provision_canonical_registry.py); the Python copy and its re-exports are
deleted. Import a service by its module: `from app.services import cache_service`.
"""
