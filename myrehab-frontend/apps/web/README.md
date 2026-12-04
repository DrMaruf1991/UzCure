# UzCure native web

This directory is the production Next.js App Router frontend for UzCure.

## Local verification

```powershell
npm ci
npm audit --audit-level=high
npm run verify
npm run test:e2e:ci
```

Production and PR previews deploy the immutable static export from `out`. See
`MIGRATION_GATE.md` for native ownership, archive isolation, and promotion
requirements.
