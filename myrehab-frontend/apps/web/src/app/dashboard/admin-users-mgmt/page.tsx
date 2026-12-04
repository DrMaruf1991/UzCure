import { WorkspaceShell } from "@/components/uz/app-shell";
import { AdminUserManagementGate } from "@/components/admin-user-management-gate";
/* Every dashboard route shipped the root layout's title, so browser tabs,
   history entries and the Next route announcer said "UzCure | Medical
   rehabilitation platform" on every screen change. The route already
   declares its own name below; this is that name, where the framework
   reads it. */
export const metadata = { title: "User management | UzCure" };

export default function Page() {
  return (
    <WorkspaceShell
      role="admin"
      eyebrow="User management"
      eyebrowI18nKey="adminUsersTitle"
      title="Users"
      titleByLanguage={{ en: "Users", uz: "Foydalanuvchilar", ru: "Пользователи", "uz-Cyrl": "Фойдаланувчилар" }}
    >
      <AdminUserManagementGate />
    </WorkspaceShell>
  );
}
