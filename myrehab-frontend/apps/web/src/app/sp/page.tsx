"use client";

/**
 * One-time password setup, reached from the account-setup SMS.
 *
 * THE DEFECT THIS CLOSES. The backend has always built the link as
 * `f"{APP_BASE_URL}/sp/{setup_token.token}"` — seven call sites across
 * patients.py:371, admin.py:1412/1774/2028, clinic_admin.py:634/1065 and
 * doctor_patient.py:936 — and `POST /api/auth/setup-password` (auth.py:1541,
 * mounted at main.py:741) has always been live. There was simply never a page
 * at `/sp/`. Measured against production 2026-08-26: `https://uzcure.com/sp/abc123`
 * answered 404, and so did the Static Web App host directly, so it was not DNS
 * or CDN. Every account-setup link ever sent led to a dead page.
 *
 * It was not a migration regression — no `/sp/` page exists in the archived
 * legacy HTML app either, and no commit ever deleted one. The SMS side and the
 * API side both shipped; the landing page never did. The endpoint was even
 * catalogued in the legacy API inventory (operation 126), which is why contract
 * checks stayed green over a feature that could not complete.
 *
 * WHY THE TOKEN IS READ FROM `location.pathname` AND NOT A ROUTE PARAM.
 * This app deploys to Azure Static Web Apps, where `next.config.ts` selects
 * `output: "export"` (a full static export). A dynamic segment cannot exist
 * under that target — an `/sp/[token]` route fails the build outright with
 * `Page "/sp/[token]" is missing "generateStaticParams()"`, and the params
 * cannot be pre-generated because setup tokens are unguessable one-time secrets.
 * So this is ONE static page, and `staticwebapp.config.json` rewrites
 * `/sp/*` onto it. A rewrite preserves the visible URL, so the token is still
 * in `location.pathname` and the existing link format keeps working unchanged —
 * no backend edit, and links already in flight stay valid.
 *
 * NO `visibility: hidden` GATE HERE — deliberately. `app/login/page.tsx` wraps
 * itself in `style={{ visibility: ready ? "visible" : "hidden" }}`, so that page
 * is blank until the i18n snapshot resolves after hydration. This one renders
 * immediately and swaps copy when `ready` flips; nothing is ever hidden.
 *
 * Deny-by-default indexing is inherited: the root layout sets
 * `robots: { index: false, follow: false }` and this segment does NOT override
 * it, unlike `/login`. A setup URL carries a live credential in its path and
 * must never be indexed.
 */

import { FormEvent, useState, useSyncExternalStore } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { BrandLogo } from "@/components/uz/brand-logo";
import { PublicControls } from "@/components/uz/public-controls";
import { apiHeaders, apiUrl } from "@/lib/api";
import { useLanguage, type LanguageCode } from "@/lib/i18n";
import { useDocumentTitle } from "@/lib/use-document-title";

// Backend contract: SetupPasswordRequest.new_password is min_length=8,
// max_length=128 (auth.py). Mirrored so the user is told before a round trip,
// but the server stays the authority.
const MIN_PASSWORD = 8;
const MAX_PASSWORD = 128;

/**
 * Pull the token out of `/sp/<token>`.
 *
 * Tolerates a trailing slash and a `basePath` prefix, and returns "" rather than
 * a partial value when the shape is not what we expect — a wrong token produces
 * the same honest "link is dead" message as an expired one, which is the right
 * outcome either way.
 */
function tokenFromPath(pathname: string): string {
  const marker = "/sp/";
  const at = pathname.indexOf(marker);
  if (at === -1) return "";
  const rest = pathname.slice(at + marker.length);
  const segment = rest.split("/")[0] ?? "";
  try {
    return decodeURIComponent(segment).trim();
  } catch {
    return segment.trim();
  }
}

type SetupCopy = {
  title: string;
  heading: string;
  body: string;
  newPassword: string;
  confirmPassword: string;
  placeholder: string;
  submit: string;
  working: string;
  successTitle: string;
  successBody: string;
  goToSignIn: string;
  tooShort: string;
  mismatch: string;
  linkDead: string;
  rateLimited: string;
  generic: string;
  missingToken: string;
  expiryNote: string;
};

const en: SetupCopy = {
  title: "Set your password | UzCure",
  heading: "Set your password",
  body: "Choose a password for your UzCure account. You will use your phone number and this password to sign in.",
  newPassword: "New password",
  confirmPassword: "Confirm password",
  placeholder: "Minimum 8 characters",
  submit: "Set password",
  working: "Setting your password...",
  successTitle: "Password set",
  successBody: "Your password is ready. Sign in with your phone number and the password you just chose.",
  goToSignIn: "Go to sign in",
  tooShort: "Use at least 8 characters.",
  mismatch: "The two passwords do not match.",
  linkDead: "This setup link is no longer valid. It may have already been used, or it may have expired after 48 hours. Ask your clinic to send a new one.",
  rateLimited: "Too many attempts. Wait an hour and try again.",
  generic: "We could not set your password. Please try again.",
  missingToken: "This setup link is incomplete. Open the full link from your SMS.",
  expiryNote: "Setup links expire 48 hours after they are sent and can be used once.",
};

const uz: SetupCopy = {
  title: "Parol oʻrnatish | UzCure",
  heading: "Parolingizni oʻrnating",
  body: "UzCure akkauntingiz uchun parol tanlang. Kirish uchun telefon raqamingiz va shu paroldan foydalanasiz.",
  newPassword: "Yangi parol",
  confirmPassword: "Parolni tasdiqlang",
  placeholder: "Kamida 8 ta belgi",
  submit: "Parolni oʻrnatish",
  working: "Parol oʻrnatilmoqda...",
  successTitle: "Parol oʻrnatildi",
  successBody: "Parolingiz tayyor. Telefon raqamingiz va yangi parol bilan kiring.",
  goToSignIn: "Kirish sahifasiga o'tish",
  tooShort: "Kamida 8 ta belgidan foydalaning.",
  mismatch: "Parollar mos kelmadi.",
  linkDead: "Bu havola endi yaroqli emas. U allaqachon ishlatilgan yoki 48 soatdan keyin muddati tugagan bo'lishi mumkin. Klinikangizdan yangi havola soʻrang.",
  rateLimited: "Juda koʻp urinish. Bir soatdan keyin qayta urinib koʻring.",
  generic: "Parolni oʻrnata olmadik. Qaytadan urinib koʻring.",
  missingToken: "Bu havola toʻliq emas. SMSʼdagi toʻliq havolani oching.",
  expiryNote: "Havola yuborilgandan keyin 48 soat amal qiladi va bir marta ishlatiladi.",
};

const ru: SetupCopy = {
  title: "Установка пароля | UzCure",
  heading: "Установите пароль",
  body: "Выберите пароль для вашей учётной записи UzCure. Для входа используйте номер телефона и этот пароль.",
  newPassword: "Новый пароль",
  confirmPassword: "Подтвердите пароль",
  placeholder: "Минимум 8 символов",
  submit: "Установить пароль",
  working: "Устанавливаем пароль...",
  successTitle: "Пароль установлен",
  successBody: "Пароль готов. Войдите, используя номер телефона и новый пароль.",
  goToSignIn: "Перейти ко входу",
  tooShort: "Используйте не менее 8 символов.",
  mismatch: "Пароли не совпадают.",
  linkDead: "Эта ссылка больше недействительна. Возможно, она уже использована или истекла через 48 часов. Попросите клинику отправить новую.",
  rateLimited: "Слишком много попыток. Повторите через час.",
  generic: "Не удалось установить пароль. Попробуйте ещё раз.",
  missingToken: "Ссылка неполная. Откройте полную ссылку из SMS.",
  expiryNote: "Ссылка действует 48 часов с момента отправки и используется один раз.",
};

const cyrl: SetupCopy = {
  title: "Парол ўрнатиш | UzCure",
  heading: "Паролингизни ўрнатинг",
  body: "UzCure аккаунтингиз учун парол танланг. Кириш учун телефон рақамингиз ва шу паролдан фойдаланасиз.",
  newPassword: "Янги парол",
  confirmPassword: "Паролни тасдиқланг",
  placeholder: "Камида 8 та белги",
  submit: "Паролни ўрнатиш",
  working: "Парол ўрнатилмоқда...",
  successTitle: "Парол ўрнатилди",
  successBody: "Паролингиз тайёр. Телефон рақамингиз ва янги парол билан киринг.",
  goToSignIn: "Кириш саҳифасига ўтиш",
  tooShort: "Камида 8 та белгидан фойдаланинг.",
  mismatch: "Пароллар мос келмади.",
  linkDead: "Бу ҳавола энди яроқли эмас. У аллақачон ишлатилган ёки 48 соатдан кейин муддати тугаган бўлиши мумкин. Клиникангиздан янги ҳавола сўранг.",
  rateLimited: "Жуда кўп уриниш. Бир соатдан кейин қайта уриниб кўринг.",
  generic: "Паролни ўрната олмадик. Қайтадан уриниб кўринг.",
  missingToken: "Бу ҳавола тўлиқ эмас. СМСдаги тўлиқ ҳаволани очинг.",
  expiryNote: "Ҳавола юборилгандан кейин 48 соат амал қилади ва бир марта ишлатилади.",
};

const setupCopy: Record<LanguageCode, SetupCopy> = { en, uz, ru, "uz-Cyrl": cyrl };

type State = "idle" | "loading" | "error" | "done";

export default function SetupPasswordPage() {
  const router = useRouter();
  const { lang, ready } = useLanguage();
  const copy = setupCopy[lang] ?? en;
  useDocumentTitle(copy.title, ready);

  // Read after mount: this page is statically exported, so the token exists only
  // in the browser's URL. Reading it during render would differ between the
  // prerendered HTML and the client and trip a hydration mismatch, so the server
  // snapshot is "" (matching the prerender) and the client snapshot reads the
  // path. useSyncExternalStore avoids the setState-in-effect the react-hooks rule
  // flags while keeping the identical read-after-mount behaviour. The token lives
  // in the URL and never changes without a navigation, so the subscribe is a noop.
  const token = useSyncExternalStore(
    () => () => {},
    () => tokenFromPath(window.location.pathname),
    () => "",
  );

  const [state, setState] = useState<State>("idle");
  const [message, setMessage] = useState("");

  async function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const formData = new FormData(event.currentTarget);
    const password = String(formData.get("new_password") ?? "");
    const confirm = String(formData.get("confirm_password") ?? "");

    if (!token) {
      setState("error");
      setMessage(copy.missingToken);
      return;
    }
    if (password.length < MIN_PASSWORD) {
      setState("error");
      setMessage(copy.tooShort);
      return;
    }
    if (password !== confirm) {
      setState("error");
      setMessage(copy.mismatch);
      return;
    }

    setState("loading");
    setMessage("");
    try {
      const response = await fetch(apiUrl("/auth/setup-password"), {
        method: "POST",
        headers: apiHeaders({ "Content-Type": "application/json" }),
        body: JSON.stringify({ token, new_password: password }),
      });

      if (!response.ok) {
        // The endpoint answers 400 for all three dead-link cases (unknown,
        // already used, expired) without distinguishing them in a stable
        // machine-readable way, so they share one honest message rather than a
        // guess. 429 is the 5/hour limiter and is named separately, because
        // "try again" is the wrong advice for it.
        if (response.status === 429) throw new Error(copy.rateLimited);
        if (response.status === 400) throw new Error(copy.linkDead);
        throw new Error(copy.generic);
      }

      setState("done");
    } catch (error) {
      setState("error");
      setMessage(error instanceof Error && error.message ? error.message : copy.generic);
    }
  }

  const busy = state === "loading";

  return (
    <main className="auth-shell">
      <header className="masthead auth-masthead">
        <Link prefetch={false} className="brand" href="/" aria-label="UzCure">
          <BrandLogo className="brand-mark" />
          <span>UzCure</span>
        </Link>
        <span className="masthead-controls">
          <PublicControls />
        </span>
      </header>

      <section className="auth-layout auth-layout-premium" aria-labelledby="sp-title">
        <div className="auth-copy auth-copy-premium">
          <h1 id="sp-title">{copy.heading}</h1>
          <p>{copy.body}</p>
          <div className="auth-assurance">
            <span>{copy.expiryNote}</span>
          </div>
        </div>

        <div className="auth-card auth-card-premium">
          {state === "done" ? (
            <div role="status">
              <div className="auth-card-heading">
                <h2>{copy.successTitle}</h2>
              </div>
              <p>{copy.successBody}</p>
              <button type="button" onClick={() => router.replace("/login")}>
                {copy.goToSignIn}
              </button>
            </div>
          ) : (
            <>
              <div className="auth-card-heading">
                <h2>{copy.heading}</h2>
              </div>
              <form onSubmit={onSubmit} noValidate>
                <label htmlFor="new_password">{copy.newPassword}</label>
                <input
                  id="new_password"
                  name="new_password"
                  type="password"
                  autoComplete="new-password"
                  placeholder={copy.placeholder}
                  minLength={MIN_PASSWORD}
                  maxLength={MAX_PASSWORD}
                  required
                  disabled={busy}
                />

                <label htmlFor="confirm_password">{copy.confirmPassword}</label>
                <input
                  id="confirm_password"
                  name="confirm_password"
                  type="password"
                  autoComplete="new-password"
                  placeholder={copy.placeholder}
                  minLength={MIN_PASSWORD}
                  maxLength={MAX_PASSWORD}
                  required
                  disabled={busy}
                />

                <button type="submit" disabled={busy}>
                  {busy ? copy.working : copy.submit}
                </button>
              </form>
            </>
          )}

          {state === "error" && message ? (
            <p role="alert" className="auth-error">
              {message}
            </p>
          ) : null}
        </div>
      </section>
    </main>
  );
}
