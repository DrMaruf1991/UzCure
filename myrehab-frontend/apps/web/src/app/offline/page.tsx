'use client';

/**
 * The offline state, migrated natively from the archived HTML application.
 *
 * WHERE THIS CAME FROM. `archive/legacy-html-reference/public/offline.html` (archive since DELETED 2026-08-26; recoverable only from git history) was
 * the only offline page in the repository. It carried clinical safety guidance —
 * specifically, what a reader must do if they are having a medical emergency and
 * the app will not load — and that guidance existed nowhere else in the native
 * app. Deleting the archive without migrating it would have discarded clinical
 * content, so it is reproduced here in full.
 *
 * WHAT WAS UPGRADED RATHER THAN COPIED. The legacy page was **English only**.
 * UzCure serves Uzbek, Russian and Uzbek-Cyrillic readers, and the one sentence
 * on that page that can affect a patient's physical safety — "do not wait for the
 * app, contact your local emergency number" — was unreadable to most of them.
 * It was translated into all four supported languages; that is the original
 * reason this is a React route and not a copied .html file.
 *
 * REMOVED 2026-10-08 (owner decision "Remove all"): that emergency-number
 * instruction. Emergency instructions are clinical safety content UzCure does
 * not hardcode. The page states the connection fact and the retry only.
 *
 * Also corrected while migrating:
 *   - the legacy page pointed `<img src="/logo.svg">` at an asset that does not
 *     exist in the native app (production answers 404 for /logo.svg), so it would
 *     have rendered a broken image. It now uses the shared BrandLogo component.
 *   - `onclick="location.reload()"` inline handler replaced with a React handler,
 *     so it survives the app's Content-Security-Policy rather than relying on
 *     inline script being permitted.
 *   - no `visibility: hidden` readiness gate (see app/login/page.tsx for why that
 *     pattern shipped a blank screen to production).
 *
 * NOTE ON ACTIVATION. Reaching this page normally requires a service worker to
 * serve it while the network is down. PWA is currently disabled in production —
 * PWA_KILL_SWITCH, PWA_OFFLINE_CACHE_ENABLED, PWA_SERVICE_WORKER_REGISTRATION_ENABLED
 * and PWA_INSTALL_PROMPT_ENABLED all read `false`. The route is nonetheless real,
 * addressable and correct, so enabling the PWA later is a configuration change
 * rather than a rebuild of lost content.
 */

import { useSyncExternalStore } from 'react';
import { RotateCcw, WifiOff } from 'lucide-react';

import { Button } from '@/components/uz/primitives';
import { Doorway } from '@/components/uz/doorway';
import { Alert } from '@/components/uz/ui/alert';
import { useLanguage, type LanguageCode } from '@/lib/i18n';
import { useDocumentTitle } from '@/lib/use-document-title';

type OfflineCopy = {
  title: string;
  eyebrow: string;
  heading: string;
  body: string;
  reassurance: string;
  retry: string;
  backOnline: string;
};

const en: OfflineCopy = {
  title: 'Offline | UzCure',
  eyebrow: 'Connection',
  heading: 'You are offline',
  body: 'UzCure needs a connection to show clinical information. Your device is not connected right now.',
  reassurance: 'Nothing you were doing has been sent. Reconnect and try again.',
  retry: 'Try again',
  backOnline: 'Your connection is back. You can try again now.',
};

const uz: OfflineCopy = {
  title: 'Oflayn | UzCure',
  eyebrow: 'Aloqa',
  heading: 'Siz oflaynsiz',
  body: "UzCure klinik maʼlumotlarni koʻrsatish uchun internetga ulanishi kerak. Qurilmangiz hozir ulanmagan.",
  reassurance: "Siz kiritgan maʼlumotlar yuborilmadi. Qayta ulaning va urinib koʻring.",
  retry: "Qayta urinib koʻrish",
  backOnline: "Aloqa tiklandi. Endi qayta urinib koʻrishingiz mumkin.",
};

const ru: OfflineCopy = {
  title: 'Нет подключения | UzCure',
  eyebrow: 'Соединение',
  heading: 'Нет подключения к интернету',
  body: 'UzCure требуется соединение, чтобы показать клиническую информацию. Ваше устройство сейчас не подключено.',
  reassurance: 'Ничего из введённого не было отправлено. Восстановите связь и попробуйте снова.',
  retry: 'Попробовать снова',
  backOnline: 'Соединение восстановлено. Теперь можно попробовать снова.',
};

const cyrl: OfflineCopy = {
  title: 'Офлайн | UzCure',
  eyebrow: 'Алоқа',
  heading: 'Сиз офлайнсиз',
  body: 'UzCure клиник маълумотларни кўрсатиш учун интернетга уланиши керак. Қурилмангиз ҳозир уланмаган.',
  reassurance: 'Сиз киритган маълумотлар юборилмади. Қайта уланинг ва уриниб кўринг.',
  retry: 'Қайта уриниб кўриш',
  backOnline: 'Алоқа тикланди. Энди қайта уриниб кўришингиз мумкин.',
};

const offlineCopy: Record<LanguageCode, OfflineCopy> = { en, uz, ru, 'uz-Cyrl': cyrl };

export default function OfflinePage() {
  const { lang, ready } = useLanguage();
  const copy = offlineCopy[lang] ?? en;
  useDocumentTitle(copy.title, ready);

  // The legacy page could only tell you to press a button and hope. Listening for
  // the browser's own online event lets the page say when retrying is worth it.
  // useSyncExternalStore is the hydration-safe way to read a browser-only value:
  // the server snapshot is `false` (matching the prerendered HTML), the client
  // snapshot reads navigator.onLine, and online/offline events drive updates —
  // with no setState-in-effect for the react-hooks rule to flag.
  const backOnline = useSyncExternalStore(
    (onStoreChange) => {
      window.addEventListener('online', onStoreChange);
      window.addEventListener('offline', onStoreChange);
      return () => {
        window.removeEventListener('online', onStoreChange);
        window.removeEventListener('offline', onStoreChange);
      };
    },
    () => (typeof navigator !== 'undefined' ? navigator.onLine : false),
    () => false,
  );

  return (
    <Doorway
      titleId="offline-title"
      tone="warning"
      icon={<WifiOff />}
      eyebrow={copy.eyebrow}
      title={copy.heading}
      description={
        <>
          <p>{copy.body}</p>
          <p>{copy.reassurance}</p>
        </>
      }
    >
      {backOnline ? (
        <Alert role="status" status="success">
          {copy.backOnline}
        </Alert>
      ) : null}

      <Button variant="primary" onClick={() => window.location.reload()} className="w-full">
        <RotateCcw aria-hidden="true" className="size-5" />
        {copy.retry}
      </Button>
    </Doorway>
  );
}
