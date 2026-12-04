'use client';

import { useLanguage } from '@/lib/i18n';
import { authUiCopy } from '@/lib/auth-ui-copy';
import { configuredPreviewDemoAccounts, type PreviewDemoAccount } from '@/lib/preview-demo-accounts';

const copy = {
  en: { title: '7 demo accounts', note: 'Preview testing accounts. Select an account to fill the sign-in form.', use: 'Use credentials' },
  ru: { title: '7 демонстрационных аккаунтов', note: 'Тестовые аккаунты предпросмотра. Выберите аккаунт, чтобы заполнить форму входа.', use: 'Заполнить форму' },
  uz: { title: '7 ta demo hisob', note: 'Oldindan koʻrish uchun test hisoblari. Kirish shaklini toʻldirish uchun hisobni tanlang.', use: 'Maʼlumotlarni kiritish' },
  'uz-Cyrl': { title: '7 та демо ҳисоб', note: 'Олдиндан кўриш учун тест ҳисоблари. Кириш шаклини тўлдириш учун ҳисобни танланг.', use: 'Маълумотларни киритиш' },
};

export function DemoCredentials({ onSelect, disabled }: { onSelect: (account: PreviewDemoAccount) => void; disabled: boolean }) {
  const { lang } = useLanguage();
  const text = copy[lang], auth = authUiCopy[lang];
  const labels = { doctor: auth.doctor, gp: auth.gp, clinic_admin: auth.clinic, nurse: auth.nurse, patient: auth.patient, caregiver: auth.caregiver, admin: auth.admin };
  if (!configuredPreviewDemoAccounts.length) return null;
  return <section aria-labelledby="demo-credentials-title" data-demo-credentials="" style={{ marginTop: 24, borderTop: '1px solid var(--color-line)', paddingTop: 16 }}>
    <h2 id="demo-credentials-title" style={{ margin: 0, fontSize: 16, lineHeight: '24px', color: 'var(--color-foreground)' }}>{text.title}</h2>
    <p style={{ margin: '4px 0 10px', fontSize: 13, lineHeight: '20px', color: 'var(--color-muted-foreground)' }}>{text.note}</p>
    <div style={{ display: 'grid', gap: 4 }}>
      {configuredPreviewDemoAccounts.map(account => <button key={account.role} type="button" data-demo-account={account.role}
        aria-label={`${text.use}: ${labels[account.role]}`} disabled={disabled} onClick={() => onSelect(account)}
        style={{ display: 'grid', gridTemplateColumns: 'minmax(0,1fr) minmax(0,1.1fr)', gap: '4px 12px', minHeight: 48, padding: '8px 10px', border: '1px solid var(--color-line)', borderRadius: 6, background: 'var(--color-weak)', color: 'var(--color-foreground)', font: 'inherit', textAlign: 'left', cursor: disabled ? 'wait' : 'pointer', overflowWrap: 'anywhere' }}>
        <span style={{ fontSize: 13, lineHeight: '20px', fontWeight: 500 }}>{labels[account.role]}</span>
        <span style={{ fontFamily: 'var(--font-mono)', fontSize: 13, lineHeight: '20px' }}>{account.phone}<br />{account.password}</span>
      </button>)}
    </div>
  </section>;
}
