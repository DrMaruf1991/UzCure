# UzCure API collection

This collection is generated source owned by the backend repository. A plain
checkout or source archive includes the exact reviewed requests; no external
submodule access is required. The previous external gitlink remains in Git
history for provenance.

Regenerate against the assembled backend's actual API composition:

```sh
python scripts/generate_bruno_collection.py
python scripts/generate_bruno_collection.py --check
```

The generator derives endpoints, request bodies and status codes from the
mounted mobile OpenAPI, and authentication roles from the reviewed mobile API
contract. The check regenerates separately and refuses missing, changed or
unexpected generated files.

Open this directory in Bruno. Copy `.env.example` to `.env` and supply your own
test credentials locally. Never commit credentials or real patient data. Local
environment files and `99 Sandbox` are human-owned and survive regeneration.
Running a request changes the selected server; generation and checking do not
send requests. Fresh scaffolds contain only Local and blank record IDs. Add a
verified isolated staging environment explicitly and obtain IDs from its real
responses before sending dependent requests. The historical Azure slot called
Staging shared the production database and is deliberately not scaffolded.
