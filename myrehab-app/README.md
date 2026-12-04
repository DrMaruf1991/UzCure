# MyRehab App

The native Android shell for MyRehab. This repository intentionally does not duplicate the frontend source tree. It consumes either a pinned frontend release artifact or an approved HTTPS deployment URL.

## Architecture

- `capacitor.config.ts` owns the native shell configuration.
- `www/` is a non-production placeholder used only when no frontend artifact or URL has been selected.
- `npm run web:fetch` replaces `www/` with an immutable frontend ZIP artifact.
- `MYREHAB_WEB_URL` switches Capacitor to an approved published frontend URL during `cap sync`.
- `android/` is generated and committed from Capacitor; iOS is explicitly out of scope for this split.

## Local Android build

Requirements: Node.js 20, JDK 21, and Android SDK 35.

```bash
npm ci
cp .env.example .env
npm run check
npx cap sync android
cd android
./gradlew assembleDebug
```

On Windows use `gradlew.bat assembleDebug`.

To package a pinned frontend artifact:

```bash
MYREHAB_FRONTEND_ARTIFACT_URL=https://example.invalid/myrehab-web.zip npm run web:fetch
npx cap sync android
```

## Release security

Never commit keystores, passwords, service-account JSON, or signing properties. Android release signing must be supplied by the protected GitHub `production` environment using `ANDROID_KEYSTORE_BASE64`, `ANDROID_KEYSTORE_PASSWORD`, `ANDROID_KEY_ALIAS`, and `ANDROID_KEY_PASSWORD`.

Repository controls and release prerequisites are listed in `docs/REPOSITORY_SETUP.md`.
