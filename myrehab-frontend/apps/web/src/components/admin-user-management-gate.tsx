"use client";

/**
 * Every account on the platform, for the system administrator
 * (GET /admin/users/management; PATCH /admin/users/{id} to deactivate or
 * reactivate one).
 *
 * LAYOUT (list page). The four account figures, then one list card: header
 * (title, matching count), the search and filter strip, the table, and the
 * range and pager in the footer. A new search or page reloads the table
 * alone; the figures and the strip stay.
 */
import { FormEvent, useEffect, useMemo, useState } from "react";
import { UserCheck, Users, UserX } from "lucide-react";

import { apiFetch } from "@/lib/api";
import { useLanguage } from "@/lib/i18n";
import { formatNumber } from "@/lib/i18n/datetime";
import { useSession } from "@/components/uz/session";
import { AdminSkeleton, ListFooter, ListToolbar, NoticeRegion, RangeText, TD_STACK, TH } from "@/components/admin-ui-parts";
import { Avatar, Badge, Button } from "@/components/uz/primitives";
import { EmptyState, ErrorState, ForbiddenState, LoadingState, SignedOutState } from "@/components/uz/states";
import { Alert } from "@/components/uz/ui/alert";
import { SearchInput, Select } from "@/components/uz/ui/field";
import { StatCard, StatStrip } from "@/components/uz/ui/layout";
import { Modal } from "@/components/uz/ui/modal";
import { Pagination } from "@/components/uz/ui/pagination";
import { Table, TableFrame, Td, Th, Tr } from "@/components/uz/ui/table";
import { WbBody, WbCard, WbHeader } from "@/components/uz/workbench";

type UserStatus = "active" | "invited" | "suspended";
type ManagedUser = {
  id: number;
  full_name: string | null;
  phone: string | null;
  role: string;
  status: UserStatus;
  is_active: boolean;
};
type Payload = {
  summary: { total_users: number; active_users: number; invited_users: number; suspended_users: number };
  users: ManagedUser[];
  pagination: { total: number; page: number; limit: number; total_pages: number };
};
type ViewState = "loading" | "signed-out" | "forbidden" | "ready" | "error";

const roles = ["admin", "clinic_admin", "doctor", "gp", "nurse", "caregiver", "patient"] as const;
const PAGE_SIZE = 25;

function roleLabel(role: string, t: (key: string, fallback: string) => string) {
  const labels: Record<string, [string, string]> = {
    admin: ["umRoleAdmin", "System admin"], clinic_admin: ["umRoleClinicAdmin", "Clinic admin"],
    doctor: ["umRoleDoctor", "Doctor"], nurse: ["umRoleNurse", "Nurse"],
    caregiver: ["umRoleCaregiver", "Caregiver"], patient: ["umRolePatient", "Patient"],
    gp: ["umRoleGp", "Family doctor"],
  };
  const label = labels[role];
  return label ? t(...label) : role;
}

const statusTone = { active: "success", invited: "brand", suspended: "warning" } as const;

function statusLabel(value: UserStatus, t: (key: string, fallback: string) => string) {
  return value === "active" ? t("umStatusActive", "Active")
    : value === "invited" ? t("umStatusInvited", "Invited")
      : t("umStatusSuspended", "Suspended");
}

const count = (value: unknown, lang: Parameters<typeof formatNumber>[0]) => (typeof value === "number" ? formatNumber(lang, value) : null);

export function AdminUserManagementGate() {
  const session = useSession();
  const { t, lang } = useLanguage();
  const [state, setState] = useState<ViewState>("loading");
  const [payload, setPayload] = useState<Payload | null>(null);
  const [role, setRole] = useState("");
  const [accountStatus, setAccountStatus] = useState("");
  const [searchDraft, setSearchDraft] = useState("");
  const [search, setSearch] = useState("");
  const [page, setPage] = useState(1);
  const [requestVersion, setRequestVersion] = useState(0);
  const [pending, setPending] = useState<ManagedUser | null>(null);
  const [saving, setSaving] = useState(false);
  const [notice, setNotice] = useState("");

  const query = useMemo(() => {
    const params = new URLSearchParams({ page: String(page), limit: String(PAGE_SIZE) });
    if (role) params.set("role", role);
    if (accountStatus) params.set("status", accountStatus);
    if (search) params.set("search", search);
    return params.toString();
  }, [accountStatus, page, role, search]);

  useEffect(() => {
    let current = true;
    async function load() {
      if (session.status === "signed-out") { setState("signed-out"); return; }
      if (session.status !== "ready") return;
      if (session.role !== "admin" && session.role !== "system_admin") { setState("forbidden"); return; }
      setState("loading");
      try {
        const response = await apiFetch(`/admin/users/management?${query}`);
        if (!current) return;
        if (response.status === 401) { setState("signed-out"); return; }
        if (response.status === 403) { setState("forbidden"); return; }
        if (!response.ok) throw new Error("users");
        setPayload(await response.json() as Payload);
        setState("ready");
      } catch {
        if (current) setState("error");
      }
    }
    void load();
    return () => { current = false; };
  }, [query, requestVersion, session.role, session.status]);

  function applySearch(event: FormEvent) {
    event.preventDefault();
    setPage(1);
    setSearch(searchDraft.trim());
  }

  function clearFilters() {
    setPage(1);
    setRole("");
    setAccountStatus("");
    setSearchDraft("");
    setSearch("");
  }

  function closeDialog() {
    setPending(null);
  }

  async function changeActiveState() {
    if (!pending) return;
    setSaving(true);
    setNotice("");
    const activating = !pending.is_active;
    try {
      const response = await apiFetch(`/admin/users/${pending.id}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ is_active: activating }),
      });
      if (!response.ok) {
        setNotice(response.status === 409
          ? t("umGuardLastAdmin", "This administrator cannot be deactivated while they are the final active administrator.")
          : t("umErrGeneric", "The action could not be completed."));
        return;
      }
      closeDialog();
      setNotice(activating
        ? t("umReactivated", "The user account was reactivated.")
        : t("umDeactivated", "The user account was deactivated."));
      setRequestVersion((value) => value + 1);
    } catch {
      setNotice(t("umErrGeneric", "The action could not be completed."));
    } finally {
      setSaving(false);
    }
  }

  /* The whole page waits only for its first answer; a new search or page
     keeps the figures and the toolbar and reloads the table alone. */
  if (state === "loading" && !payload) return <AdminSkeleton figures={4} label={t("umLoading", "Loading users…")} />;
  if (state === "signed-out") return <SignedOutState />;
  if (state === "forbidden") return <ForbiddenState heading={t("accessRestrictedNotice", "This page is restricted.")} />;
  if ((state === "error" && !payload) || !payload) return <ErrorState heading={t("adminUsersError", "We could not load user management.")} onRetry={() => setRequestVersion((value) => value + 1)} />;

  const filtered = Boolean(role || accountStatus || search);
  const users = Array.isArray(payload.users) ? payload.users : [];
  const totalPages = Math.max(payload.pagination.total_pages, 1);
  const total = payload.pagination.total;
  const first = (Math.max(payload.pagination.page, 1) - 1) * (payload.pagination.limit || PAGE_SIZE);

  return <div className="flex min-w-0 flex-col gap-section">
    <StatStrip aria-label={t("umSummary", "User account summary")} className="sm:grid-cols-2 xl:grid-cols-4">
      <StatCard label={t("umStatTotal", "Total users")} source="summary.total_users" value={count(payload.summary.total_users, lang)} />
      <StatCard label={t("umStatActive", "Active")} source="summary.active_users" value={count(payload.summary.active_users, lang)} />
      <StatCard label={t("umStatInvited", "Invited")} source="summary.invited_users" value={count(payload.summary.invited_users, lang)} />
      <StatCard label={t("umStatSuspended", "Suspended")} source="summary.suspended_users" value={count(payload.summary.suspended_users, lang)} />
    </StatStrip>

    {/* `.admin-user-notice` is the live region the e2e flows read. */}
    <NoticeRegion dismissLabel={t("alertDismiss", "Dismiss")} notice={pending ? "" : notice} onDismiss={() => setNotice("")} />

    <WbCard aria-labelledby="um-list-title">
      <WbHeader
        meta={`${t("umResultCount", "Matching users")}: ${formatNumber(lang, total)}`}
        title={t("adminUsersMgmt", "Users")}
        titleId="um-list-title"
      />
      <ListToolbar
        actions={<Button size="sm" type="submit" variant="secondary">{t("umSearchAction", "Search")}</Button>}
        filters={<>
          <Select
            aria-label={t("umFilterRole", "Role")}
            className="w-44"
            onValueChange={(value) => { setPage(1); setRole(value); }}
            options={[{ value: "", label: t("umFilterAll", "All roles") }, ...roles.map((value) => ({ value, label: roleLabel(value, t) }))]}
            size="sm"
            value={role}
          />
          <Select
            aria-label={t("umFilterStatus", "Status")}
            className="w-44"
            onValueChange={(value) => { setPage(1); setAccountStatus(value); }}
            options={[{ value: "", label: t("umFilterAllStatuses", "All statuses") }, ...(["active", "invited", "suspended"] as const).map((value) => ({ value, label: statusLabel(value, t) }))]}
            size="sm"
            value={accountStatus}
          />
        </>}
        onSubmit={applySearch}
        role="search"
        search={<SearchInput
          aria-label={t("umSearchExact", "Exact name, phone, or ID")}
          maxLength={120}
          onChange={(event) => setSearchDraft(event.target.value)}
          placeholder={t("umSearchExact", "Exact name, phone, or ID")}
          value={searchDraft}
        />}
      />
      <WbBody flush>
        {state === "error"
          ? <ErrorState heading={t("adminUsersError", "We could not load user management.")} inline onRetry={() => setRequestVersion((value) => value + 1)} />
          : state === "loading"
            ? <div className="py-2"><LoadingState inline label={t("umLoading", "Loading users…")} localized rows={4} /></div>
            : users.length
              /* TableFrame is the focusable, labelled scroll region: an overflow-x
                 host that cannot take focus cannot be scrolled by keyboard (axe
                 scrollable-region-focusable). */
              ? <TableFrame className="rounded-none border-0 shadow-none" labelledBy="um-list-title">
                <Table caption={t("adminUsersMgmt", "Users")} stack>
                  <thead><tr>
                    <Th className={TH}>{t("umColName", "Name")}</Th>
                    <Th className={`${TH} md:max-xl:hidden`}>{t("umColPhone", "Phone")}</Th>
                    <Th className={TH}>{t("umColRole", "Role")}</Th>
                    <Th className={TH}>{t("umColStatus", "Status")}</Th>
                    <Th align="end" className={TH}><span className="sr-only">{t("umColActions", "Actions")}</span></Th>
                  </tr></thead>
                  <tbody>{users.map((user) => {
                    const isSelf = user.id === session.userId;
                    const name = user.full_name || t("commonNotProvided", "Not provided");
                    return <Tr key={user.id}>
                      <Td className={TD_STACK} data-lead="">
                        <span className="flex min-w-0 items-center gap-3">
                          <Avatar className="size-8" name={user.full_name || String(user.id)} />
                          <span className="flex min-w-0 flex-col gap-0.5">
                            <span className="flex flex-wrap items-center gap-2 text-label-sm text-foreground">
                              {name}
                              {isSelf ? <Badge tone="brand">{t("umYou", "You")}</Badge> : null}
                            </span>
                            <span className="text-paragraph-xs text-muted-foreground tabular-nums">
                              {t("umColId", "ID")} {user.id}
                              {/* Between 768 and 1280px the phone column gives its width
                                  to the others and its value sits here instead. */}
                              <span className="hidden md:max-xl:inline">{` · ${user.phone || t("commonNotProvided", "Not provided")}`}</span>
                            </span>
                          </span>
                        </span>
                      </Td>
                      <Td className={`${TD_STACK} whitespace-nowrap text-muted-foreground tabular-nums md:max-xl:hidden`} data-label={t("umColPhone", "Phone")}><span>{user.phone || t("commonNotProvided", "Not provided")}</span></Td>
                      <Td className={TD_STACK} data-label={t("umColRole", "Role")}><span>{roleLabel(user.role, t)}</span></Td>
                      <Td className={TD_STACK} data-label={t("umColStatus", "Status")}><span><Badge dot tone={statusTone[user.status] ?? "neutral"}>{statusLabel(user.status, t)}</Badge></span></Td>
                      <Td align="end" className={TD_STACK} data-label={t("umColActions", "Actions")}>
                        <span>
                          <Button
                            aria-label={`${user.is_active ? t("umActionDeactivate", "Deactivate") : t("umActionReactivate", "Reactivate")}: ${name}`}
                            disabled={isSelf || saving}
                            onClick={() => { setNotice(""); setPending(user); }}
                            size="sm"
                            title={isSelf ? t("umGuardSelf", "You cannot deactivate your own account.") : undefined}
                            variant={user.is_active ? "secondary" : "lighter"}
                          >
                            {user.is_active ? <UserX aria-hidden="true" className="size-4" /> : <UserCheck aria-hidden="true" className="size-4" />}
                            {user.is_active ? t("umActionDeactivate", "Deactivate") : t("umActionReactivate", "Reactivate")}
                          </Button>
                        </span>
                      </Td>
                    </Tr>;
                  })}</tbody>
                </Table>
              </TableFrame>
              : filtered
                ? <EmptyState onClearFilters={clearFilters} size="inline" variant="no-results" />
                : <EmptyState icon={<Users />} size="inline" title={t("umEmpty", "No users found.")} />}
      </WbBody>
      {state !== "error" && users.length ? (
        <ListFooter pager={<Pagination disabled={state === "loading"} label={t("umPagination", "User list pages")} onPageChange={setPage} page={page} totalPages={totalPages} />}>
          <RangeText from={first + 1} to={first + users.length} total={total} />
        </ListFooter>
      ) : null}
    </WbCard>

    {/* No close button and Cancel first: the confirmation opens focused on
        Cancel, never on the state-changing action. */}
    <Modal
      description={pending?.full_name || pending?.phone}
      footer={<>
        <Button data-autofocus="" disabled={saving} onClick={closeDialog} variant="secondary">{t("umCancel", "Cancel")}</Button>
        <Button disabled={saving} onClick={() => void changeActiveState()} variant={pending?.is_active ? "danger" : "primary"}>{saving ? t("umSaving", "Saving…") : t("umConfirmAction", "Confirm")}</Button>
      </>}
      hideClose
      onClose={closeDialog}
      open={pending !== null}
      title={pending?.is_active ? t("umConfirmDeactivate", "Deactivate this user?") : t("umConfirmReactivate", "Reactivate this user?")}
      titleId="admin-user-confirm-title"
    >
      {notice ? <Alert role="alert" size="xsmall" status="error">{notice}</Alert> : null}
    </Modal>
  </div>;
}
