# UzCure

Combined source repository for the [UzCure platform](https://github.com/DrMaruf1991/UzCure). The four components are ordinary directories, so a single clone includes their source without access to private submodules.

| Directory | Component |
| --- | --- |
| [Backend](myrehab-backend/) | FastAPI backend, migrations and platform services |
| [Rehabilitation engine](rehab-generation-engine-v2/) | Rehabilitation generation engine; current v4 package is in `uzcure-v4-engine/` |
| [Web application](myrehab-frontend/apps/web/) | Next.js web application |
| [Mobile application](myrehab-app/) | Capacitor Android application |

[components.lock.json](components.lock.json) records the exact source revisions imported. This is a source consolidation, not a new production deployment. The backend and engine include shared historical modules; their directories are preserved independently to avoid changing runtime imports.

See each component's README, dependency manifests and environment examples for setup. Supply credentials through your own environment or secret manager. Browser checks require explicitly configured test accounts. No production account credentials are provided.

## Clone the repository

```sh
git clone https://github.com/DrMaruf1991/UzCure.git
cd UzCure
```

Repository: [DrMaruf1991/UzCure](https://github.com/DrMaruf1991/UzCure). See the [security guidance](SECURITY.md) before contributing data or credentials.

## Publication boundary

This repository starts with a new history. The previous repository and the four source repositories remain private. Historical audit captures, operational logs, private response records, document dumps and visual test baselines are not published. These omissions are intentional: visual tests require fresh synthetic baselines, and historical audit tools may refer to private evidence that is not included here.

The source retains synthetic test fixtures and exercise registry definitions. [PUBLICATION_AUDIT.md](PUBLICATION_AUDIT.md) describes the checks and their scope. Original component license notices remain applicable; this consolidation does not grant additional rights to third-party materials.

## Engine checks

From `rehab-generation-engine-v2/uzcure-v4-engine/`, install the test dependencies in your own virtual environment, then run `python -X utf8 -m pytest -q tests`. PostgreSQL and externally provisioned integration checks require their documented environment and may skip when absent. The publication does not imply that every service integration has been exercised.
