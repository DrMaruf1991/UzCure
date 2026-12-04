# UzCure v4.1 — reabilitatsiya rejasi qoralamasini tuzuvchi servis

Case (shifokor yozgan holat) → 3 mantiqiy AI qadami → shifokor tasdig'iga boradigan qoralama reja, 4 tilda.

```
case ─► 0 PREPARE (kod: maxfiylik) ─► 1 ASSESS (AI) ─► RETRIEVE (kod: registr + PubMed/openFDA)
     ─► 2 AUTHOR (AI, inglizcha master) ─► CHECK (kod) ─► 3 VERIFY (AI; ≤1 repair + 1 recheck)
     ─► RELEASE (kod: ushlash, shifokor ro'yxati) ─► LOCALIZE (AI: ru, uz-Latn, uz-Cyrl; kod tekshiruvi) ─► RENDER
```
- Bilim manbalari: mashqlar registri (yagona ichki klinik manba), case'dan iqtibos qilingan faktlar, PubMed/openFDA.
- Natija **har doim** `DOCTOR_REVIEW` (o'tkir holatda `BLOCKED`). Tasdiqlanmagan element hech qachon ko'rsatilmaydi.
- DrMaruf auditi (2026-11-17) probe'lari: 24 → 0–1; AI hay'at 7.0 → 7.58 (uning 4 case'ida).
- Bitta reja: 118–171 s; o‘rtacha ~0.82$, max ~0.96$ (5/20 $/1M jadval; dori jadvali va parhez bilan).

Hujjatlar: **`docs/DRMARUF-QADAMLAR.md` (nimadan boshlash, qadamma-qadam)** · `INTEGRATION.md` (API shartnomasi, xato kodlari, platformaga ulash) · `docs/handoff.md`.

## Production holati (2026-11-25)

| | |
|---|---|
| Bu repo `main` | production'da ishlayotgan kodning o'zi (commit tarixi bilan, `rehab-generation-engine-v2/uzcure-v4` papkasidan ajratilgan) |
| Production image | `uzcure-v4:rel-y-4858bb23` (konteyner `uzcure-v4-prod-api`); ushbu jadval faqat production holatini bildiradi |
| Avvalgi joyi | `DrMaruf1991/rehab-generation-engine-v2`, branch `codex/rehab-production-fixes-20261123`, papka `uzcure-v4/` |
| Tillar | reja shifokor tilida tayyorlanadi; boshqa tillar so'ralganda (`UZCURE_V4_LAZY_LANGUAGES`, platforma sozlamasi) |
| Bitta reja (production, 2026-11-24) | ~185 s dvigatel + ~20 s platforma; jadval narxi ~1.10$ (5/20 $/1M), OpenAI Standard tarifida ~0.51$ |
| Testlar | `python -m pytest -q tests` — pulsiz, ~30 s |

Har o'zgarish alohida branch + PR orqali kiradi. Deployment faqat production uchun: staging yoki preview'ga deploy qilinmaydi. PR merge qilish deployment emas. Production release oldidan testlar, ishlayotgan kod bilan taqqoslash, tekshirilgan database backup va rollback uchun eski image talab qilinadi; faol generation job'lari tugamaguncha restart qilinmaydi.

### Production audit migratsiyasi

`sql/002_generation_audit.sql` ishlayotgan production konteyneridan aynan olingan. U `uzcure_v4_jobs` o'zgarishlarini append-only jurnalga yozadi; klinik matn o'rniga digest va texnik dalillar saqlanadi. Yangi database'da maintenance owner avval `001_uzcure_v4_jobs.sql`, keyin `002_generation_audit.sql` ni qo'llaydi. `002` bir martalik migratsiya: mavjud production jurnaliga qayta qo'llamang yoki uni o'chirib qayta yaratmang. Bu PR SQL'ni saqlaydi, database'ga qo'llamaydi.

## Tarkib

| Fayl | Nima |
|---|---|
| `uzcure_v4/engine.py` | dvigatel: ASSESS → AUTHOR → VERIFY, tekshiruvlar, ushlash, shifokor ro'yxati, tarjima, render |
| `uzcure_v4/core.py` | provayder chaqiruvi (xato kodlari, muddat, qayta urinish), maxfiylik filtri, PubMed/openFDA |
| `uzcure_v4/registry.py`, `dose.py` | `exercise_library` dan faqat o'qish, dozani normallashtirish, qidiruv indeksi |
| `uzcure_v4/service.py` | navbat, back-pressure, takroriy so'rov, muddat, progress, xato kodlari, job logi |
| `uzcure_v4/store.py` | job saqlash: xotira (test) yoki Postgres (production); qayta ishga tushishda tiklash |
| `uzcure_v4/api.py` | HTTP API (stdlib), sinov sahifasi |
| `sql/001_uzcure_v4_jobs.sql` | job jadvali |
| `sql/002_generation_audit.sql` | production append-only audit jurnali va job trigger'i |
| `tests/` | pulsiz testlar + `audit_probes.py` (DrMaruf auditi invariantlari) |

## Ishga tushirish — Docker

```bash
cp .env.example .env          # OPENAI_API_KEY, DATABASE_URL, V4_API_TOKEN, V4_JOB_STORE=postgres
# Faqat yangi database: maintenance owner bilan, shu tartibda.
# Mavjud production'da qo'llangan migratsiyalarni qayta bajarmang.
psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f sql/001_uzcure_v4_jobs.sql
psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f sql/002_generation_audit.sql
# docker-compose.example.yml da platforma tarmog'i nomini yozing (docker network ls)
docker compose -f docker-compose.example.yml up -d --build
curl -s http://127.0.0.1:8090/health          # {"ok":true,"ready":true,...}
```
Birinchi ishga tushishda registr embedding'i quriladi (bir marta, ~0.01–0.03$, `/data` volume'da keshlanadi).

## Production tekshiruv ro'yxati

| # | Talab | Qanday |
|---|---|---|
| 1 | Job'lar restartda yo'qolmasin | `V4_JOB_STORE=postgres`; restartda yarim qolganlar `SERVICE_RESTARTED` bo'ladi |
| 2 | Kirish faqat backend'dan | `V4_API_TOKEN` majburiy; port faqat ichki tarmoqda / nginx ortida |
| 3 | Registrga faqat o'qish | `DATABASE_URL` uchun `exercise_library` va `exercise_registry_dose_receipts` jadvallariga `SELECT` huquqli rol (`audit_logs` talab qilinmaydi); job jadvali uchun alohida yozish roli (`V4_JOBS_DATABASE_URL`) |
| 3a | Avtomatik registr sinxronizatsiyasi va kvitansiya shartnomasi | `V4_REGISTRY_SOURCE=postgres`, `V4_REGISTRY_RECEIPT_PROJECTION=required` (standart; `exercise_registry_dose_receipts` jadvali bo'lmasa yoki o'qilmasa yuklash rad etiladi), `V4_REGISTRY_SYNC_INTERVAL_S=60` (bitta `REPEATABLE READ, READ ONLY` tranzaksiyada fingerprint + qatorlar), `V4_REGISTRY_SNAPSHOT_FILE` (ixtiyoriy, faqat integritet va vektorlar tekshirilgandan keyin atomar yoziladi) |
| 3b | Kontentga bog'langan vektor keshi va tarixiy snapshot'lar | Vektor keshi (`vectors-v2-<hash>.json`, format 3) faqat embedding kirishlariga (`documents_hash`, `exercise_ids`, `model`, `dimensions`, `document_version`, `max_document_chars`) bog'langan: faqat metadata yoki doza kvitansiyasi o'zgarganda provayder chaqirilmaydi va yangi vektor fayli yozilmaydi. Tarixiy `registry-<content_hash>.jsonl` snapshot'lari saqlanib qoladi (`V4_SNAPSHOT_CACHE_SIZE=8`); ko'p davrli eski job'lar uchun `V4_LEGACY_REGISTRY_BINDINGS_FILE` (yopiq UTC davrlar + aniq `job_id`/`request_key`/`created_at` per-job bog'lash, `V4_LEGACY_REGISTRY_HASH` bilan birga ishlatilmaydi, noto'g'ri/kelajakdagi hash'siz job'lar 409 bilan rad etiladi) |
| 3c | Registr yo'naltirgan PubMed dalillari chegarasi | Zararli bo'lmagan domenlarda faqat `direct_exercise_guideline` yozuvlaridagi PMID'lar aniq NCBI `efetch.fcgi` tekshiruvini yo'naltiradi (retraksiya + mavjud abstrakt + savolga moslik tekshiruvi va jarayon ichidagi cheklangan kesh bilan, `source_channel=registry_guided_pubmed`, `retraction_status=pubmed_current`). Faqat registr sarlavhasi/xulosasi hech qachon `status=ok` yoki dalil bo'la olmaydi; topilmagan, qaytarib olingan, abstraktsiz yoki mavzuga mos kelmaydigan PMID'lar oddiy PubMed qidiruviga qaytadi. `indirect_specialty_guideline`, past ishonchlilikdagi yozuvlar va zarar domenlari har doim to'g'ridan-to'g'ri PubMed (+ openFDA) orqali tekshiriladi |
| 4 | Muddat | `V4_JOB_DEADLINE_S=330` (egasining 360 s chegarasi ichida); frontend 360 s dan keyin kutmaydi |
| 5 | Yuklama | `V4_WORKERS` × ~1 reja/2 daqiqa = o'tkazuvchanlik; `V4_MAX_QUEUE` dan oshsa 503 + Retry-After |
| 6 | PubMed chegarasi | ko'p foydalanuvchida `V4_NCBI_API_KEY` (10 so'rov/s) |
| 7 | Narx nazorati | `V4_BUDGET_USD` (ixtiyoriy qattiq chegara); har job narxi logda va natijada |
| 8 | Maxfiylik | platforma `known_identifiers` (bemor ismi va h.k.) yuboradi; loglarda case matni yo'q |
| 9 | Kuzatuv | har job tugaganda bitta log qatori: `job <id> <status> code= seconds= queue= calls= cost= withheld= review= degraded=` |
| 10 | Saqlash muddati | `uzcure_v4_jobs` dagi eski job'larni platforma siyosati bo'yicha o'chirish (masalan 90 kun) |
| 11 | Reliz 2026-12-04 bayroqlari (production'da yoqilgan; o'chirish = `0`) | `UZCURE_VOCAB_EXTRA=1` — kodsiz registr yorliqlari uchun lug'at kengaytmasi (`data/condition_vocab_extra.json`; kodsiz qatorlar 5,099 → 1,298). `V4_REGISTRY_CORRECTIONS=1` — yuklashdagi registr tuzatishi R1 (ortostatik qoida seans ichidagi to'xtatish mezoni; 1,376 qator; `exercise_library` ga yozilmaydi, faqat aynan eski matnli qatorga qo'llanadi; `/v1/meta` → `registry.load_time_corrections`) |
| 12 | Dalillar keshi | `V4_PUBMED_CACHE_FILE=/data/pubmed-cache.json` (24 soat, cheklangan, faqat aniq javoblar) + `V4_NCBI_API_KEY`. Kunlik yangilash (bepul): `tools/prewarm_pubmed.py /data/registry-snapshot.jsonl --refresh` va `tools/prewarm_openfda.py tools/common_rehab_drugs.txt` (serverda `/etc/cron.d/uzcure-v4-prewarm`, 21:00 UTC). Ishlab turgan servis yangilangan faylni qayta ishga tushirmasdan oladi |

## Sinash

```bash
python3 -m unittest discover -s tests                     # pulsiz, tarmoqsiz
# Alohida test database'da sql/001 va sql/002 ni avval qo'llang.
V4_TEST_PG_URL=postgresql://... python3 -m pytest -q tests   # haqiqiy Postgres bilan, audit testi ham
python3 tests/audit_probes.py natijalar.json              # audit invariantlari real natijalarda
```
Sinov sahifasi: `V4_TEST_UI=1` va `http://127.0.0.1:8090/#token=<V4_API_TOKEN>`.

## Sozlamalar
Hammasi `.env.example` da izohlari bilan. Modellar va effort o'lchangan konfiguratsiyada turadi.
