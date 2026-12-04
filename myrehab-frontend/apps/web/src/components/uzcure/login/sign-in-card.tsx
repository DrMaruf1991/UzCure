'use client';

import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { useCallback, useEffect, useRef, useState, type ClipboardEvent, type FormEvent } from 'react';

import { apiHeaders, apiUrl, rememberClinicSlug, rememberCsrfToken } from '@/lib/api';
import { routeAfterSignIn } from '@/lib/doctor-specialty';
import { authUiCopy } from '@/lib/auth-ui-copy';
import { useLanguage } from '@/lib/i18n';
import type { UzcureCopy } from '@/lib/uzcure-copy';
import { DemoCredentials } from './demo-credentials';

/**
 * The sign-in card — three screens in one component, as uzcure-static/js/login.js
 * has it: the form, the 6-cell SMS code, and the success screen with its
 * progress bar.
 *
 * WHAT IS REAL AND WHAT IS STILL MOCKED.
 *
 * The password tab calls this repo's existing auth client rather than the
 * source's 900 ms `setTimeout`, because that client exists and the brief says to
 * use it where it does: `POST /auth/login`, the same TEMP_PASSWORD_EXPIRED and
 * must-change-password branches the previous sign-in form handled, and
 * `routeAfterSignIn()` for the destination. The success screen is then what the
 * reader sees while the redirect happens — which is exactly what its copy
 * ("Shifokor kabinetingiz ochilmoqda…") says it is — and the router runs when
 * the bar fills.
 *
 * The SMS tab stays mocked. This client has no sign-in-by-SMS endpoint: its
 * only OTP flow is `/auth/register/verify`, which completes a REGISTRATION and
 * would create an account rather than sign an existing user in. Every mocked
 * hop is marked `TODO: connect API`.
 *
 * PASTING A CODE. The source relies on a multi-character `value` arriving at a
 * cell, which `maxlength="1"` prevents in Chrome, so pasting a code never
 * actually spread there. The paste is handled explicitly here so the behaviour
 * the design describes is the behaviour you get.
 */
type Step = 'form' | 'code' | 'done';
type Mode = 'password' | 'sms';

const RESEND_SECONDS = 59;
const PROGRESS_STEP_MS = 40;
const PROGRESS_INCREMENT = 2;
/** The source's simulated round trips, kept for the still-mocked SMS path. */
const MOCK_REQUEST_MS = 900;
const MOCK_VERIFY_MS = 800;

class LocalizedAuthError extends Error {}

function formatPhone(value: string): string {
  const d = value.replace(/\D/g, '').replace(/^998/, '').slice(0, 9);
  return [d.slice(0, 2), d.slice(2, 5), d.slice(5, 7), d.slice(7, 9)].filter(Boolean).join(' ');
}

const inputShell = (border: string, ring: string, padding: string) => ({
  display: 'flex',
  alignItems: 'center',
  gap: '10px',
  height: '44px',
  padding,
  borderRadius: '10px',
  border: `1px solid ${border}`,
  background: '#FFFFFF',
  boxShadow: ring,
  transition: 'border-color .15s ease,box-shadow .15s ease',
});

const fieldInput = {
  flex: 1,
  minWidth: 0,
  height: '100%',
  border: 0,
  outline: 0,
  background: 'transparent',
  font: 'inherit',
  fontSize: '14px',
  color: '#0E121B',
};

const labelText = { fontWeight: 500, fontSize: '14px', lineHeight: '20px' };

const primaryButton = {
  marginTop: '4px',
  appearance: 'none' as const,
  border: 0,
  cursor: 'pointer',
  height: '46px',
  borderRadius: '10px',
  background: '#335CFF',
  color: '#FFFFFF',
  fontFamily: 'inherit',
  fontWeight: 500,
  fontSize: '15px',
  display: 'flex',
  alignItems: 'center',
  justifyContent: 'center',
  gap: '8px',
  boxShadow: '0 10px 24px -10px rgba(51,92,255,.6),inset 0 1px 0 rgba(255,255,255,.16)',
  transition: 'background .15s ease,transform .15s ease',
};

const errorBox = {
  display: 'flex',
  alignItems: 'center',
  gap: '8px',
  padding: '10px 12px',
  borderRadius: '10px',
  background: '#FFEBEC',
  color: '#D02533',
  fontSize: '13px',
  lineHeight: '18px',
};

function Spinner() {
  return (
    <span
      style={{
        width: '16px',
        height: '16px',
        borderRadius: '50%',
        border: '2px solid rgba(255,255,255,.35)',
        borderTopColor: '#FFFFFF',
        animation: 'uzspin .7s linear infinite',
      }}
    />
  );
}

export function SignInCard({ c }: { c: UzcureCopy['login'] }) {
  const router = useRouter();
  const { lang } = useLanguage();
  const auth = authUiCopy[lang];

  const [mode, setMode] = useState<Mode>('password');
  const [step, setStep] = useState<Step>('form');
  const [phone, setPhone] = useState('');
  const [password, setPassword] = useState('');
  const [showPw, setShowPw] = useState(false);
  const [remember, setRemember] = useState(true);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  /* EVERY field that is wrong, not only the first: each is announced as
     invalid and pointed at the error (WCAG 3.3.1). A field's mark clears as
     soon as the user edits it. */
  const [invalidFields, setInvalidFields] = useState<Array<'phone' | 'password'>>([]);
  const [focus, setFocus] = useState('');
  const [code, setCode] = useState<string[]>(['', '', '', '', '', '']);
  const [timer, setTimer] = useState(0);
  const [progress, setProgress] = useState(0);

  /** Where a successful sign-in goes once the progress bar fills. */
  const destination = useRef<string | null>(null);
  const cells = useRef<(HTMLInputElement | null)[]>([]);
  const mockTimeout = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);

  const digits = phone.replace(/\D/g, '');

  useEffect(() => () => clearTimeout(mockTimeout.current), []);

  // The 59-second resend countdown.
  useEffect(() => {
    if (timer <= 0) return;
    const tick = setInterval(() => setTimer((s) => (s <= 1 ? 0 : s - 1)), 1000);
    return () => clearInterval(tick);
  }, [timer]);

  // The success screen's progress bar, and the redirect it is covering.
  useEffect(() => {
    if (step !== 'done') return;
    if (progress >= 100) {
      if (destination.current) router.replace(destination.current);
      return;
    }
    const tick = setTimeout(() => setProgress((p) => p + PROGRESS_INCREMENT), PROGRESS_STEP_MS);
    return () => clearTimeout(tick);
  }, [step, progress, router]);

  const finish = useCallback(() => {
    setStep('done');
    setLoading(false);
    setProgress(0);
    setError('');
  }, []);

  const startTimer = () => setTimer(RESEND_SECONDS);

  async function signInWithPassword() {
    setLoading(true);
    setError('');
    try {
      const response = await fetch(apiUrl('/auth/login'), {
        method: 'POST',
        credentials: 'include',
        headers: apiHeaders({ 'Content-Type': 'application/json' }),
        // The repo's own placeholder documents this shape, and it is what the
        // previous sign-in form sent for the same number.
        body: JSON.stringify({ phone: `+998 ${phone}`, password }),
      });
      if (!response.ok) {
        const failure = (await response.json().catch(() => null)) as
          | { error?: { code?: string } }
          | null;
        // An administrator-issued password stops working after 72 hours and
        // fails with the same 401 as a wrong one; without the code the reader
        // is told to check details that are correct.
        if (failure?.error?.code === 'TEMP_PASSWORD_EXPIRED') throw new LocalizedAuthError(auth.pwExpired);
        if (response.status === 401 || failure?.error?.code === 'UNAUTHORIZED') {
          throw new LocalizedAuthError(auth.loginMismatch);
        }
        throw new LocalizedAuthError(auth.loginFailed);
      }
      const payload = (await response.json()) as {
        role?: string | null;
        current_clinic_slug?: string | null;
        csrf_token?: string | null;
        must_change_password?: boolean | null;
      };
      rememberClinicSlug(payload.current_clinic_slug);
      rememberCsrfToken(payload.csrf_token);
      // A temporary password opens a session that may do nothing else, so the
      // one thing it can do comes first.
      destination.current =
        payload.must_change_password === true ? '/password-change' : await routeAfterSignIn(payload.role);
      finish();
    } catch (failure) {
      setLoading(false);
      setError(failure instanceof LocalizedAuthError ? failure.message : auth.genericLoginFailed);
    }
  }

  function requestSmsCode() {
    setLoading(true);
    setError('');
    clearTimeout(mockTimeout.current);
    // TODO: connect API — this client has no sign-in-by-SMS endpoint yet. Its
    // only OTP route, /auth/register/verify, completes a registration.
    mockTimeout.current = setTimeout(() => {
      setLoading(false);
      setStep('code');
      setCode(['', '', '', '', '', '']);
      startTimer();
      setTimeout(() => cells.current[0]?.focus(), 60);
    }, MOCK_REQUEST_MS);
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (loading) return;
    const wrong: Array<'phone' | 'password'> = [];
    if (digits.length !== 9) wrong.push('phone');
    if (mode === 'password' && password.length < 6) wrong.push('password');
    setInvalidFields(wrong);
    if (wrong.length) {
      // The alert names the first problem; every wrong field is marked.
      setError(wrong[0] === 'phone' ? c.errorPhone : c.errorPassword);
      return;
    }
    if (mode === 'sms') requestSmsCode();
    else void signInWithPassword();
  }

  function verify(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (code.join('').length !== 6) {
      setError(c.errorCode);
      return;
    }
    setLoading(true);
    setError('');
    clearTimeout(mockTimeout.current);
    // TODO: connect API — verify the SMS code once a sign-in-by-SMS endpoint
    // exists, then set `destination.current` from its response as the password
    // path above does.
    mockTimeout.current = setTimeout(() => {
      destination.current = null;
      finish();
    }, MOCK_VERIFY_MS);
  }

  function writeCode(index: number, raw: string) {
    const value = (raw || '').replace(/\D/g, '');
    const next = code.slice();
    if (value.length > 1) {
      value
        .slice(0, 6 - index)
        .split('')
        .forEach((digit, k) => {
          next[index + k] = digit;
        });
      setCode(next);
      setError('');
      cells.current[Math.min(5, index + value.length)]?.focus();
      return;
    }
    next[index] = value;
    setCode(next);
    setError('');
    if (value && index < 5) cells.current[index + 1]?.focus();
  }

  function onPaste(index: number, event: ClipboardEvent<HTMLInputElement>) {
    const pasted = event.clipboardData.getData('text').replace(/\D/g, '');
    if (pasted.length < 2) return;
    event.preventDefault();
    writeCode(index, pasted);
  }

  const isInvalid = (field: 'phone' | 'password') => invalidFields.includes(field);
  const ring = (field: string) => (focus === field ? '0 0 0 3px rgba(51,92,255,.16)' : 'none');
  const border = (field: string) => (focus === field ? '#335CFF' : '#EBEBEB');
  const isPassword = mode === 'password';
  const tabOn = { background: '#FFFFFF', color: '#0E121B', boxShadow: '0 1px 2px rgba(14,18,27,.08)' };
  const tabOff = { background: 'transparent', color: '#525866', boxShadow: 'none' };
  const phoneMasked = `+998 ${digits.slice(0, 2) || '••'} ••• •• ${digits.slice(7, 9) || '••'}`;

  return (
    <div data-sign-in-card="" style={{ width: '100%', maxWidth: '400px', animation: 'uzrise-login .45s cubic-bezier(.16,1,.3,1) both' }}>
      {step === 'form' ? (
        <>
          <span
            style={{
              width: '52px',
              height: '52px',
              borderRadius: '14px',
              display: 'grid',
              placeItems: 'center',
              background: '#EBF1FF',
              color: '#335CFF',
              fontSize: '24px',
              boxShadow: 'inset 0 0 0 1px #C0D5FF',
            }}
          >
            <i className="ri-shield-user-line" aria-hidden="true" />
          </span>
          <h1
            id="sign-in-title"
            style={{
              margin: '20px 0 0',
              fontFamily: 'var(--font-display)',
              fontWeight: 500,
              fontSize: '32px',
              lineHeight: '40px',
              letterSpacing: '-.02em',
            }}
          >
            {c.title}
          </h1>
          <p style={{ margin: '8px 0 0', fontSize: '15px', lineHeight: '22px', color: '#525866' }}>{c.subtitle}</p>

          {/* The two sign-in modes are tabs over one form: their state is
              exposed (role, aria-selected), not only painted (WCAG 4.1.2). */}
          <div
            role="tablist"
            aria-labelledby="sign-in-title"
            style={{
              marginTop: '28px',
              display: 'grid',
              gridTemplateColumns: '1fr 1fr',
              gap: '2px',
              padding: '3px',
              borderRadius: '10px',
              background: '#F7F7F7',
              border: '1px solid #EBEBEB',
            }}
          >
            <button
              type="button"
              role="tab"
              aria-selected={isPassword}
              aria-controls="sign-in-form"
              onClick={() => {
                setMode('password');
                setError('');
                setInvalidFields([]);
              }}
              style={{
                appearance: 'none',
                border: 0,
                cursor: 'pointer',
                padding: '8px 12px',
                borderRadius: '8px',
                font: '500 14px/20px inherit',
                fontFamily: 'inherit',
                transition: 'background .15s ease,color .15s ease',
                ...(isPassword ? tabOn : tabOff),
              }}
            >
              {c.tabPassword}
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={!isPassword}
              aria-controls="sign-in-form"
              onClick={() => {
                setMode('sms');
                setError('');
                setInvalidFields([]);
              }}
              style={{
                appearance: 'none',
                border: 0,
                cursor: 'pointer',
                padding: '8px 12px',
                borderRadius: '8px',
                font: '500 14px/20px inherit',
                fontFamily: 'inherit',
                transition: 'background .15s ease,color .15s ease',
                ...(isPassword ? tabOff : tabOn),
              }}
            >
              {c.tabSms}
            </button>
          </div>

          <form
            id="sign-in-form"
            role="tabpanel"
            aria-labelledby="sign-in-title"
            onSubmit={submit}
            style={{ marginTop: '20px', display: 'flex', flexDirection: 'column', gap: '16px' }}
          >
            <label style={{ display: 'flex', flexDirection: 'column', gap: '6px' }}>
              <span style={labelText}>{c.phoneLabel}</span>
              <span style={inputShell(border('phone'), ring('phone'), '0 12px')}>
                <i className="ri-phone-line" style={{ fontSize: '18px', color: '#A3A3A3' }} aria-hidden="true" />
                <span style={{ fontWeight: 500, fontSize: '14px', color: '#525866' }}>+998</span>
                <span style={{ width: '1px', height: '20px', background: '#EBEBEB' }} />
                <input
                  type="tel"
                  aria-invalid={isInvalid('phone') || undefined}
                  aria-describedby={isInvalid('phone') ? 'sign-in-error' : undefined}
                  inputMode="numeric"
                  autoComplete="tel"
                  name="phone"
                  placeholder={c.phonePlaceholder}
                  value={phone}
                  onChange={(event) => {
                    setPhone(formatPhone(event.target.value));
                    setError('');
                    setInvalidFields((fields) => fields.filter((field) => field !== 'phone'));
                  }}
                  onFocus={() => setFocus('phone')}
                  onBlur={() => setFocus('')}
                  style={{ ...fieldInput, letterSpacing: '.02em' }}
                />
              </span>
            </label>

            {isPassword ? (
              <>
                <label style={{ display: 'flex', flexDirection: 'column', gap: '6px' }}>
                  <span style={{ display: 'flex', alignItems: 'center' }}>
                    <span style={labelText}>{c.passwordLabel}</span>
                    <a
                      href="#"
                      onClick={(event) => {
                        event.preventDefault();
                        setMode('sms');
                        setError('');
                      }}
                      style={{ marginLeft: 'auto', fontWeight: 500, fontSize: '13px', lineHeight: '20px' }}
                    >
                      {c.forgot}
                    </a>
                  </span>
                  <span style={inputShell(border('pw'), ring('pw'), '0 6px 0 12px')}>
                    <i className="ri-lock-2-line" style={{ fontSize: '18px', color: '#A3A3A3' }} aria-hidden="true" />
                    <input
                      autoComplete="current-password"
                      name="password"
                      aria-invalid={isInvalid('password') || undefined}
                      aria-describedby={isInvalid('password') ? 'sign-in-error' : undefined}
                      placeholder={c.passwordPlaceholder}
                      type={showPw ? 'text' : 'password'}
                      value={password}
                      onChange={(event) => {
                        setPassword(event.target.value);
                        setError('');
                        setInvalidFields((fields) => fields.filter((field) => field !== 'password'));
                      }}
                      onFocus={() => setFocus('pw')}
                      onBlur={() => setFocus('')}
                      style={fieldInput}
                    />
                    <button
                      type="button"
                      aria-label={c.showPassword}
                      className="l-h1"
                      onClick={() => setShowPw((v) => !v)}
                      style={{
                        appearance: 'none',
                        border: 0,
                        background: 'transparent',
                        cursor: 'pointer',
                        width: '32px',
                        height: '32px',
                        borderRadius: '8px',
                        display: 'grid',
                        placeItems: 'center',
                        color: '#525866',
                        fontSize: '18px',
                      }}
                    >
                      <i className={showPw ? 'ri-eye-off-line' : 'ri-eye-line'} aria-hidden="true" />
                    </button>
                  </span>
                </label>
                <label
                  style={{ display: 'flex', alignItems: 'center', gap: '10px', cursor: 'pointer', userSelect: 'none' }}
                >
                  <input
                    type="checkbox"
                    checked={remember}
                    onChange={(event) => setRemember(event.target.checked)}
                    style={{
                      position: 'absolute',
                      width: '1px',
                      height: '1px',
                      padding: 0,
                      margin: '-1px',
                      overflow: 'hidden',
                      clip: 'rect(0 0 0 0)',
                      whiteSpace: 'nowrap',
                      border: 0,
                    }}
                  />
                  <span
                    aria-hidden="true"
                    style={{
                      width: '18px',
                      height: '18px',
                      borderRadius: '5px',
                      display: 'grid',
                      placeItems: 'center',
                      border: `1px solid ${remember ? '#335CFF' : '#D1D1D1'}`,
                      background: remember ? '#335CFF' : '#FFFFFF',
                      color: '#FFFFFF',
                      fontSize: '13px',
                      transition: 'background .15s ease,border-color .15s ease',
                    }}
                  >
                    <i className="ri-check-line" style={{ opacity: remember ? 1 : 0 }} />
                  </span>
                  <span style={{ fontSize: '14px', lineHeight: '20px', color: '#525866' }}>{c.remember}</span>
                </label>
              </>
            ) : null}

            {error ? (
              <div id="sign-in-error" role="alert" style={errorBox}>
                <i className="ri-error-warning-fill" style={{ fontSize: '16px' }} aria-hidden="true" />
                <span>{error}</span>
              </div>
            ) : null}

            <button type="submit" className="l-h2 l-h3" data-sign-in-submit="" style={primaryButton}>
              {loading ? <Spinner /> : null}
              <span>{loading ? c.submitLoading : isPassword ? c.submitPassword : c.submitSms}</span>
            </button>
          </form>

          <DemoCredentials disabled={loading} onSelect={account => {
            setMode('password');
            setPhone(formatPhone(account.phone));
            setPassword(account.password);
            setError('');
            setInvalidFields([]);
          }} />

          <div
            style={{
              marginTop: '24px',
              display: 'flex',
              alignItems: 'center',
              gap: '12px',
              color: '#A3A3A3',
              fontSize: '12px',
              lineHeight: '16px',
            }}
          >
            <span style={{ flex: 1, height: '1px', background: '#EBEBEB' }} />
            {c.or}
            <span style={{ flex: 1, height: '1px', background: '#EBEBEB' }} />
          </div>
          {/* TODO: connect API — OneID is inert in the approved design and has
              no endpoint in this client yet. */}
          <button
            type="button"
            className="l-h4"
            style={{
              marginTop: '16px',
              width: '100%',
              appearance: 'none',
              cursor: 'pointer',
              height: '44px',
              borderRadius: '10px',
              border: '1px solid #D1D1D1',
              background: '#FFFFFF',
              color: '#0E121B',
              fontFamily: 'inherit',
              fontWeight: 500,
              fontSize: '14px',
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'center',
              gap: '10px',
              transition: 'background .15s ease,border-color .15s ease',
            }}
          >
            <i className="ri-shield-check-line" style={{ fontSize: '18px', color: '#335CFF' }} aria-hidden="true" />
            {c.oneId}
          </button>

          <p style={{ margin: '24px 0 0', fontSize: '14px', lineHeight: '20px', color: '#525866', textAlign: 'center' }}>
            {c.notConnected}{' '}
            <Link prefetch={false} href="/#tariflar" style={{ fontWeight: 500 }}>
              {c.requestAccess}
            </Link>
          </p>
        </>
      ) : null}

      {step === 'code' ? (
        <>
          <button
            type="button"
            onClick={() => {
              setTimer(0);
              setStep('form');
              setError('');
              setLoading(false);
            }}
            style={{
              appearance: 'none',
              border: 0,
              background: 'transparent',
              cursor: 'pointer',
              padding: 0,
              display: 'inline-flex',
              alignItems: 'center',
              gap: '6px',
              fontFamily: 'inherit',
              fontWeight: 500,
              fontSize: '14px',
              color: '#525866',
            }}
          >
            <i className="ri-arrow-left-line" aria-hidden="true" />
            {c.back}
          </button>
          <span
            style={{
              marginTop: '20px',
              width: '52px',
              height: '52px',
              borderRadius: '14px',
              display: 'grid',
              placeItems: 'center',
              background: '#EBF1FF',
              color: '#335CFF',
              fontSize: '24px',
              boxShadow: 'inset 0 0 0 1px #C0D5FF',
            }}
          >
            <i className="ri-message-3-line" aria-hidden="true" />
          </span>
          <h1
            style={{
              margin: '20px 0 0',
              fontFamily: 'var(--font-display)',
              fontWeight: 500,
              fontSize: '32px',
              lineHeight: '40px',
              letterSpacing: '-.02em',
            }}
          >
            {c.codeTitle}
          </h1>
          <p style={{ margin: '8px 0 0', fontSize: '15px', lineHeight: '22px', color: '#525866' }}>
            {c.codeSentLead}
            <span style={{ fontWeight: 500, color: '#0E121B' }}>{phoneMasked}</span>
            {c.codeSentTail}
          </p>

          <form onSubmit={verify} style={{ marginTop: '28px' }}>
            <div style={{ display: 'grid', gridTemplateColumns: 'repeat(6,minmax(0,1fr))', gap: '8px' }}>
              {code.map((value, i) => (
                <input
                  key={i}
                  ref={(node) => {
                    cells.current[i] = node;
                  }}
                  inputMode="numeric"
                  maxLength={1}
                  autoComplete="one-time-code"
                  aria-label={`${c.codeTitle} ${i + 1}`}
                  value={value}
                  onChange={(event) => writeCode(i, event.target.value)}
                  onPaste={(event) => onPaste(i, event)}
                  onKeyDown={(event) => {
                    if (event.key === 'Backspace' && !code[i] && i > 0) cells.current[i - 1]?.focus();
                  }}
                  style={{
                    width: '100%',
                    height: '56px',
                    borderRadius: '12px',
                    border: `1px solid ${value ? '#335CFF' : '#EBEBEB'}`,
                    background: '#FFFFFF',
                    textAlign: 'center',
                    fontFamily: 'var(--font-mono)',
                    fontSize: '22px',
                    color: '#0E121B',
                    outline: 0,
                    boxShadow: value ? '0 0 0 3px rgba(51,92,255,.12)' : 'none',
                    transition: 'border-color .15s ease,box-shadow .15s ease',
                  }}
                />
              ))}
            </div>
            {error ? (
              <div role="alert" style={{ ...errorBox, marginTop: '14px' }}>
                <i className="ri-error-warning-fill" style={{ fontSize: '16px' }} aria-hidden="true" />
                <span>{error}</span>
              </div>
            ) : null}
            <button
              type="submit"
              className="l-h5"
              data-sign-in-verify=""
              style={{
                ...primaryButton,
                marginTop: '20px',
                width: '100%',
                boxShadow: '0 10px 24px -10px rgba(51,92,255,.6)',
                transition: 'background .15s ease',
              }}
            >
              {loading ? <Spinner /> : null}
              {c.verify}
            </button>
          </form>
          <p style={{ margin: '20px 0 0', fontSize: '14px', lineHeight: '20px', color: '#525866', textAlign: 'center' }}>
            {timer === 0 ? (
              <a
                href="#"
                onClick={(event) => {
                  event.preventDefault();
                  startTimer();
                }}
                style={{ fontWeight: 500 }}
              >
                {c.resend}
              </a>
            ) : (
              <>
                {c.resendWait}{' '}
                <span style={{ fontFamily: 'var(--font-mono)', color: '#0E121B' }}>
                  {`0:${String(timer).padStart(2, '0')}`}
                </span>
              </>
            )}
          </p>
        </>
      ) : null}

      {step === 'done' ? (
        <div style={{ textAlign: 'center' }}>
          <span
            style={{
              margin: '0 auto',
              width: '64px',
              height: '64px',
              borderRadius: '50%',
              display: 'grid',
              placeItems: 'center',
              background: '#335CFF',
              color: '#FFFFFF',
              fontSize: '30px',
              boxShadow: '0 0 0 8px #EBF1FF',
            }}
          >
            <i className="ri-check-line" aria-hidden="true" />
          </span>
          <h1
            style={{
              margin: '24px 0 0',
              fontFamily: 'var(--font-display)',
              fontWeight: 500,
              fontSize: '32px',
              lineHeight: '40px',
              letterSpacing: '-.02em',
            }}
          >
            {c.doneTitle}
          </h1>
          <p style={{ margin: '8px 0 0', fontSize: '15px', lineHeight: '22px', color: '#525866' }}>{c.doneBody}</p>
          <div
            style={{
              margin: '24px auto 0',
              maxWidth: '240px',
              height: '4px',
              borderRadius: '999px',
              background: '#EBEBEB',
              overflow: 'hidden',
            }}
          >
            <div
              style={{
                height: '100%',
                width: `${progress}%`,
                borderRadius: '999px',
                background: '#335CFF',
                transition: 'width .1s linear',
              }}
            />
          </div>
          <button
            type="button"
            onClick={() => {
              destination.current = null;
              setStep('form');
              setPassword('');
              setCode(['', '', '', '', '', '']);
              setProgress(0);
            }}
            style={{
              marginTop: '24px',
              appearance: 'none',
              border: 0,
              background: 'transparent',
              cursor: 'pointer',
              fontFamily: 'inherit',
              fontWeight: 500,
              fontSize: '14px',
              color: '#335CFF',
            }}
          >
            {c.otherAccount}
          </button>
        </div>
      ) : null}
    </div>
  );
}
