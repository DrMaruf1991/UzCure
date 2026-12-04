"use client";

/**
 * Required specialty selection for a doctor with no recorded specialty (ADD-SPEC-005).
 *
 * Names every specialty through useSpecialtyNames() (lib/specialties.ts, the one
 * read of GET /eb-feed/specialties) and shows the titles the API returns (ADD-SPEC-008: practitioner titles supplied by the backend, not a
 * web-side table). Saves with PUT /eb-feed/profession, then continues to the
 * workspace the doctor was headed for, where MyHub is already scoped to the
 * saved specialty.
 *
 * The list is a native radio group filtered by a search box. The search rule is
 * the vocabulary's own (useSpecialtyNames().matches): the reader's title, the
 * English title, the key, or the key with spaces. Subspecialties
 * are optional free text. The server decides whether each belongs to the chosen
 * specialty (422 unsupported_subspecialty) and nothing is inferred here.
 */
import { useEffect, useId, useMemo, useRef, useState, type FormEvent, type KeyboardEvent } from "react";
import { useRouter } from "next/navigation";
import { X } from "lucide-react";

import { apiFetch } from "@/lib/api";
import { clearClinicalDrafts } from "@/lib/clinical-drafts";
import { routeForRole } from "@/lib/role-route";
import { useLanguage } from "@/lib/i18n";
import { useSpecialtyNames } from "@/lib/specialties";
import { sharedUiCopy } from "@/lib/shared-ui-copy";
import { cn } from "@/lib/utils";
import { Button, buttonVariants } from "@/components/uz/primitives";
import { Alert } from "@/components/uz/ui/alert";
import { Radio } from "@/components/uz/ui/choice";
import { Field, Input, SearchInput } from "@/components/uz/ui/field";
import {
  readSpecialtyRequired,
  safeReturnPath,
} from "@/lib/doctor-specialty";

type LoadState = "loading" | "ready" | "signed-out" | "forbidden" | "error";

const MAX_SUBSPECIALTY = 100;

export function SpecialtySelectionForm({ next }: { next: string | null }) {
  const { lang } = useLanguage();
  /* /specialty is a public-scope route (no workspace corpus), so its words
     come from the page's own four-language table. */
  const copy = sharedUiCopy[lang];
  const router = useRouter();
  const [state, setState] = useState<LoadState>("loading");
  const [nonce, setNonce] = useState(0);
  const specialties = useSpecialtyNames();
  const [query, setQuery] = useState("");
  const [selected, setSelected] = useState<string | null>(null);
  const [subDraft, setSubDraft] = useState("");
  const [subs, setSubs] = useState<string[]>([]);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const inFlight = useRef(false);
  const listLabelId = useId();
  const destination = safeReturnPath(next) ?? routeForRole("doctor") ?? "/dashboard";

  useEffect(() => {
    const controller = new AbortController();
    (async () => {
      const session = await apiFetch("/auth/session-context", { signal: controller.signal });
      if (session.status === 401) return setState("signed-out");
      if (!session.ok) throw new Error(`session ${session.status}`);
      const role = ((await session.json()) as { role?: string | null }).role;
      if (role !== "doctor") {
        // Only doctors choose a specialty; anyone else continues to their own workspace.
        router.replace(routeForRole(role) ?? "/dashboard");
        return setState("forbidden");
      }
      // A doctor the server does not hold (a recorded specialty, or a read-only
      // demonstration session) never sees this step.
      if (!(await readSpecialtyRequired(controller.signal))) {
        router.replace(destination);
        return;
      }
      setState("ready");
    })().catch(() => {
      if (controller.signal.aborted) return;
      setState("error");
    });
    return () => controller.abort();
  }, [nonce, destination, router]);

  // No back-out (ADD-SPEC-009): while the step is shown, browser Back stays on
  // it. One extra entry is pushed and re-pushed on every popstate, so Back is
  // answered by the step itself rather than by a held workspace or the login
  // page. Sign-out and the language switch remain the ways to leave.
  useEffect(() => {
    if (state !== "ready") return;
    const stay = () => window.history.pushState(null, "", window.location.href);
    stay();
    window.addEventListener("popstate", stay);
    return () => window.removeEventListener("popstate", stay);
  }, [state]);

  async function signOut() {
    try {
      await apiFetch("/auth/logout", { method: "POST" });
    } catch {
      /* the redirect below still leaves the step */
    } finally {
      clearClinicalDrafts(); // no unsent clinical text stays for the next account (N4)
      router.replace("/login");
      router.refresh();
    }
  }

  const visible = useMemo(() => {
    const title = (key: string) => specialties.label(key) ?? key.replaceAll("_", " ");
    return specialties.keys
      .filter((key) => specialties.matches(key, query))
      .sort((a, b) => title(a).localeCompare(title(b), lang === "uz-Cyrl" ? "uz" : lang));
  }, [specialties, lang, query]);

  function addSub() {
    const value = subDraft.trim().replace(/\s+/g, " ");
    if (!value) return;
    if (!subs.some((existing) => existing.toLocaleLowerCase() === value.toLocaleLowerCase())) setSubs([...subs, value]);
    setSubDraft("");
  }

  function onSubKey(event: KeyboardEvent<HTMLInputElement>) {
    if (event.key === "Enter") {
      event.preventDefault();
      addSub();
    }
  }

  async function save(event: FormEvent) {
    event.preventDefault();
    if (!selected) {
      setError(copy.specStepChooseFirst);
      return;
    }
    if (inFlight.current) return;
    inFlight.current = true;
    setSaving(true);
    setError(null);
    try {
      const pending = subDraft.trim() ? [...subs, subDraft.trim()] : subs;
      const response = await apiFetch("/eb-feed/profession", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ specialty: selected, subspecialties: pending }),
      });
      if (response.status === 422) {
        const detail = String(((await response.json().catch(() => ({}))) as { detail?: unknown; error?: { message?: unknown } }).detail ?? "");
        setError(
          detail.includes("subspecialty")
            ? copy.specStepSubRejected
            : copy.specStepRejected,
        );
        return;
      }
      if (!response.ok) throw new Error(`eb-feed/profession ${response.status}`);
      // Saved. Whether the specialty is already "verified" or still "pending"
      // (account approval, clinic membership) is the server's state. The
      // workspace opens either way, and MyHub states its own waiting state.
      router.replace(destination);
    } catch {
      setError(copy.specStepSaveFailed);
    } finally {
      inFlight.current = false;
      setSaving(false);
    }
  }

  if (state === "loading" || state === "forbidden" || (state === "ready" && specialties.status === "loading")) {
    return (
      <div aria-busy="true" className="grid gap-3" role="status">
        <p className="text-paragraph-sm text-muted-foreground">{copy.specStepLoading}</p>
        <span className="uz-shimmer h-10 rounded-[10px] bg-weak" />
        <span className="uz-shimmer h-48 rounded-lg bg-weak" />
      </div>
    );
  }
  if (state === "signed-out") {
    return (
      <div className="grid gap-3">
        <Alert status="information">{copy.specStepSignedOut}</Alert>
        {/* A document navigation, as before: signing in starts a fresh page. */}
        <a className={cn(buttonVariants({ variant: "primary" }), "no-underline")} href="/login">{copy.specStepGoSignIn}</a>
      </div>
    );
  }
  if (state === "error" || specialties.status === "failed") {
    return (
      <div className="grid gap-3">
        <Alert role="alert" status="error">{copy.specStepLoadFailed}</Alert>
        <Button className="w-full" variant="secondary" onClick={() => { if (specialties.status === "failed") { window.location.reload(); return; } setState("loading"); setNonce((n) => n + 1); }}>
          {copy.sharedStateRetry}
        </Button>
      </div>
    );
  }

  const selectedLabel = selected ? specialties.label(selected) ?? selected.replaceAll("_", " ") : null;

  return (
    <form className="grid gap-6" onSubmit={save} noValidate>
      <div className="grid gap-4">
        <Field label={copy.specStepSearchLabel}>
          {(control) => (
            <SearchInput
              data-specialty-search=""
              placeholder={copy.specStepSearchPlaceholder}
              value={query}
              onChange={(event) => setQuery(event.target.value)}
              {...control}
            />
          )}
        </Field>

        <fieldset className="grid min-w-0 gap-2">
          <legend id={listLabelId} className="text-label-sm text-foreground">
            {copy.specStepListLabel}
          </legend>
          <p className="text-paragraph-xs text-muted-foreground tabular-nums" role="status" aria-live="polite">
            {copy.specStepShownCount.replace("{count}", String(visible.length))}
          </p>
          <div className="max-h-[min(22rem,45vh)] overflow-y-auto rounded-lg border border-line" data-testid="specialty-options">
            {visible.length === 0 ? (
              <p className="px-panel py-4 text-paragraph-sm text-muted-foreground">{copy.specStepNoMatch}</p>
            ) : (
              <ul className="grid divide-y divide-line">
                {visible.map((key) => (
                  <li data-specialty-option={key} key={key}>
                    {/* The whole row is the target; the native radio keeps the
                        group's arrow keys and its accessible name. */}
                    <Radio
                      checked={selected === key}
                      className={cn("px-3 transition-colors duration-200 hover:bg-weak", selected === key && "bg-primary-soft hover:bg-primary-soft")}
                      label={<span className="break-words">{specialties.label(key) ?? key.replaceAll("_", " ")}</span>}
                      name="specialty"
                      onChange={() => setSelected(key)}
                      value={key}
                    />
                  </li>
                ))}
              </ul>
            )}
          </div>
        </fieldset>
      </div>

      <div className="grid gap-2">
        <Field label={copy.specStepSubLabel}>
          {(control) => (
            <div className="flex gap-2">
              <Input
                className="min-w-0"
                maxLength={MAX_SUBSPECIALTY}
                placeholder={copy.specStepSubPlaceholder}
                value={subDraft}
                onChange={(event) => setSubDraft(event.target.value)}
                onKeyDown={onSubKey}
                {...control}
              />
              <Button variant="secondary" size="sm" onClick={addSub} disabled={!subDraft.trim()}>
                {copy.specStepSubAdd}
              </Button>
            </div>
          )}
        </Field>
        {subs.length ? (
          <ul className="flex flex-wrap gap-2" aria-label={copy.specStepSubLabel}>
            {subs.map((sub) => (
              <li key={sub} className="inline-flex max-w-full items-center gap-1 rounded-sm bg-weak pl-3 text-paragraph-sm text-foreground">
                <span className="min-w-0 break-words">{sub}</span>
                <Button
                  variant="ghost"
                  size="sm"
                  className="w-10 px-0"
                  aria-label={`${copy.specStepSubRemove}: ${sub}`}
                  onClick={() => setSubs(subs.filter((existing) => existing !== sub))}
                >
                  <X aria-hidden="true" className="size-4" />
                </Button>
              </li>
            ))}
          </ul>
        ) : null}
      </div>

      {error ? <Alert role="alert" status="error">{error}</Alert> : null}

      <div className="grid gap-2">
        <Button type="submit" variant="primary" className="h-auto min-h-11 w-full py-3 text-center whitespace-normal" disabled={saving} aria-busy={saving || undefined} data-testid="specialty-save">
          {saving
            ? copy.specStepSaving
            : selectedLabel
              ? `${copy.specStepSaveAs}: ${selectedLabel}`
              : copy.specStepSave}
        </Button>
        <Button variant="ghost" className="w-full" onClick={() => void signOut()} data-testid="specialty-sign-out">
          {copy.specStepSignOut}
        </Button>
      </div>
    </form>
  );
}
