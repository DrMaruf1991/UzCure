# UzCure — Landing, Login, Loader (static HTML/CSS/JS)

Ushbu papka UzCure'ning yangi dizaynini **build'siz** ishlaydigan HTML/CSS/JS ko'rinishida saqlaydi. Brauzerda `index.html` ni oching — hammasi shu yerning o'zida ishlaydi (lokal server tavsiya etiladi: `npx serve .`).

Maqsad: bu dizaynni `myrehab-frontend` (Next.js) loyihasida `redesignui` branch'ida **asosiy landing** sifatida, eskisining o'rniga, 1:1 qayta qurish.

## Claude Code uchun topshiriq

> `uzcure-static/` papkasidagi dizaynni `redesignui` branch'ida mavjud landing o'rniga qo'y. Loyihadagi til marshrutlari (`/[locale]`), i18n va komponent konvensiyalarini saqla. Vizual natija `index.html`, `login.html` va loader bilan piksel darajasida bir xil bo'lsin. Barcha matnlarni tarjima fayllariga ko'chir (uz — asosiy; ru va uz-Cyrl kalitlarini qo'sh). Animatsiyalar (canvas EKG, CTA to'lqinlari, tab-slider, FAQ, til menyusi, hisoblagichlar) `useEffect` ichida ishlasin va unmount'da tozalansin.

Tavsiya etilgan tuzilma:

```
app/[locale]/page.tsx            ← index.html
app/[locale]/login/page.tsx      ← login.html
components/landing/Navbar.tsx
components/landing/Hero.tsx       (canvas: EKG ritm)
components/landing/Services.tsx   ("Rejalashtirilgan davolash" — marquee + hisoblagichlar)
components/landing/Features.tsx   (Klinik imkoniyatlar)
components/landing/Steps.tsx      (01–04 bosqichlar ro'yxati)
components/landing/Analytics.tsx  (ixcham stat kartasi: sparkline + ko'rsatkichlar)
components/landing/Security.tsx   (shifokor rasmi)
components/landing/Pricing.tsx
components/landing/Cta.tsx        (canvas: to'lqin chiziqlar)
components/landing/Faq.tsx
components/landing/Footer.tsx
components/ui/PageLoader.tsx      ← js/loader.js
public/uzcure/…                  ← assets/, fonts/
```

## Fayllar

| Fayl | Nima |
|---|---|
| `index.html` | Landing (barcha sectionlar) |
| `login.html` | Login: Parol / SMS kod, OTP, muvaffaqiyat holati |
| `css/tokens.css` | AlignUI dizayn tokenlari (ranglar, tipografiya, radius, soya) + Inter `@font-face` |
| `css/landing.css`, `css/login.css` | Keyframe'lar, reset, scrollbar, hover/active holatlari (`.l-hN`, `.u-hN` klasslar) |
| `css/loader.css` | Loader keyframe'lari |
| `js/runtime.js` | ~100 qatorli mini-runtime: `DCLogic` (setState/renderVals) + `data-*` binder |
| `js/landing.js`, `js/login.js` | Sahifa logikasi (`class Component`) — React'ga deyarli bevosita ko'chadi |
| `js/loader.js` | `[data-uz-loader]` elementiga loader o'rnatadi (`data-theme="dark|light"`) |
| `assets/` | `logo-white.svg`, `logo-dark.svg`, `logo.svg`, `clinical-doctor.png` |
| `fonts/` | Inter 400/500/600 (24pt, 28pt) |

### Binder atributlari (React'ga o'girishda)

- `data-text="x"` → `{x}`
- `data-tpl-style="a:{{ x }}"` → `style={{ a: x }}`
- `data-prop-value="x"` → `value={x}`
- `data-on="click:fn;input:fn2"` → `onClick={fn} onChange={fn2}`
- `data-if="x"` → `{x && (…)}`
- `data-for="list" data-as="c"` + `<template>` → `{list.map(c => …)}`

`renderVals()` qaytargan obyekt — komponentning props/derived state'i. Inline `style` lar va hover klasslar aniq qiymatlar manbai; Tailwind ishlatilsa, shu qiymatlarni arbitrary value sifatida ko'chiring.

## Dizayn tokenlari

- **Ko'k (primary):** `#335CFF`, hover `#2547D0`, dark `#1F3BAD`, och: `#EBF1FF` `#D5E2FF` `#C0D5FF` `#97BAFF` `#6895FF`
  - Grafik seriyalari: `#335CFF` (to'liq chiziq + maydon) va `#6895FF` (punktir). `#97BAFF` oq fonda 1.9:1 — ma'lumot chizig'i uchun juda och.
- **Qora:** matn `#0E121B`, sub-matn `#525866`, soft `#6B7280`, footer fon `#0E121B`
- **Oq / kulrang:** `#FFFFFF`, `#F7F7F7` (section fon), chegara `#EBEBEB` / `#D1D1D1`
- **Hero / navbar / loader foni:** `#0B1A33` (navy)
- **Radius:** 6, 8, 10, 12, 16, 20, 24, 999px
- **Soya:** md `0 16px 32px -12px rgba(14,18,27,.12)`; ko'k tugma `0 10px 24px -10px rgba(51,92,255,.55)`
- **Shriftlar:** Inter (matn), Inter Display (sarlavhalar), DM Mono (raqam/vaqt); ikonlar — RemixIcon 4.5 (CDN)

## Xatti-harakatlar

- **Navbar:** tepada shaffof, oq matn/logo; 12px dan keyin oq fon + blur + `#EBEBEB` chegara + soya, matn qora, logo `logo-dark.svg`. Til tanlash: icon + label + chevron, dropdown (O‘zbek / Ruscha / O‘zbek kirill), Esc va tashqariga bosish yopadi.
- **Hero:** matn bloki (nishon, sarlavha, matn, ikki tugma) barcha kengliklarda vertikal va gorizontal markazda. `#uz-dna` canvas'da EKG chizig'i (tez yuruvchi nuqta + so'nuvchi iz + R-cho'qqida halqa), o'rta qismi sarlavha ostida xira, ikki chetida to'liq kuchda.
- **Rejalashtirilgan davolash:** 2 qator qarama-qarshi marquee, 4 hisoblagich 0→qiymat (900ms, ease-out cubic).
- **Qadamlar 01–04:** to'rtta bosqich ro'yxati; 5.2s da navbat bilan ustki chiziq to'ladi (01→04 tartibini ko'rsatadi). Mock UI paneli (qabul formasi, qoralama, tekshiruvchi, yetkazish ro'yxati) olib tashlangan — shuning uchun bosiladigan tab ham yo'q.
- **Tahlil:** matn chapda, ixcham stat kartasi o'ngda — yonma-yon (≥~680px da; torroqda ustma-ust). Kartada: haftalik bemor oqimi katta raqam + sparkline (sparkline haftaning o'z diapazoniga miqyoslangan — shakl sparklineda, daraja raqamda), ostida rejaga rioya foizi, keyin uchta klinik ko'rsatkich qatori va har birining ostida o'z chizig'i. Eski to'liq grafik paneli (Hafta/Oy/Yil, hover tooltip, o'qlar), "Avtomatik eslatmalar" lentasi va "Xodimlar jadvali" vidjetlari olib tashlangan — kartada JS animatsiya yo'q, faqat CSS.
- **CTA:** 26 ta to'lqin chiziq + 5 ta nur zarra, kursor tomon egiladi; ekrandan tashqarida chizilmaydi.
- **FAQ:** bitta vaqtda bitta ochiq, `+` 45° aylanadi.
- **Katta ekranlar:** `>1440px` da butun sahifa `zoom = vw/1440` (max 2.67) — FHD/2K/4K'da "full screen" ko'rinish.
- **Loader:** blur fon (`rgba(11,26,51,.62)` + `backdrop-filter: blur(16px)`), "Yuklanmoqda…" + EKG trace; `window.load` dan keyin kamida 600ms, max 8s, 0.5s fade.
- **Login:** telefon avtoformat `90 123 45 67`; validatsiya (9 raqam, parol ≥6); SMS rejimida 6 katakli OTP (paste tarqaladi, Backspace orqaga), 59s qayta yuborish taymeri; muvaffaqiyat ekrani progress bilan. Backend ulanmagan — hammasi mock.

## Eslatmalar

- Grafik qiymatlari, eslatma matnlari, jadval vaqtlari — namuna ma'lumot.
- "OneID orqali kirish" tugmasi hozircha harakatsiz.
- Rasm `clinical-doctor.png` 900px ga kichraytirilgan; 4K uchun kattaroq original kerak bo'lishi mumkin.
- `prefers-reduced-motion` hali hisobga olinmagan — Next.js versiyasida qo'shish tavsiya etiladi.
