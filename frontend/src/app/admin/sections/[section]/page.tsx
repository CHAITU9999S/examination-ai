"use client";

import { useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import AdminSectionNavigation from "../../components/AdminSectionNavigation";

const API_URL = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

type SectionItem = { title: string; description: string; href: string; related?: SectionItem[] };

const sections: Record<string, { title: string; description: string; items: SectionItem[] }> = {
  users: {
    title: "User Management",
    description: "Create accounts, manage user status, review activity, and access retained records.",
    items: [
      { title: "Creation", description: "Create Admin, Examiner, and Student accounts.", href: "/admin/users?view=create" },
      { title: "User Management", description: "View account status and activate, deactivate, or delete users.", href: "/admin/users?view=manage" },
      { title: "Activity Logs", description: "Review activity by Admin, Examiner, and Student in chronological order.", href: "/admin/activity-logs" },
      { title: "Retained Data", description: "Review preserved examinations, submissions, and audit records.", href: "/admin/retained-data" },
    ],
  },
  admins: {
    title: "Admins",
    description: "Administrator account management and administrator activity records.",
    items: [
      { title: "Admin Management", description: "Create, activate, deactivate, and manage administrator accounts.", href: "/admin/admins", related: [
        { title: "Retained Data", description: "Review and delete completed records preserved after account deletion.", href: "/admin/retained-data" },
      ] },
      { title: "Admin Activity Logs", description: "Review actions performed by Admin accounts.", href: "/admin/activity-logs" },
    ],
  },
  examiners: {
    title: "Examiners",
    description: "Examiner account management and activity records.",
    items: [
      { title: "Examiner Management", description: "Create, activate, deactivate, and manage Examiner accounts.", href: "/admin/examiners" },
      { title: "Examiner Activity Logs", description: "Review examinations and question banks added, updated, or deleted by Examiners.", href: "/admin/examiner-activity-logs" },
    ],
  },
  students: {
    title: "Students",
    description: "Student accounts, examination schedules, and performance.",
    items: [
      { title: "Student Management", description: "View and manage registered Student accounts.", href: "/admin/students" },
      { title: "Student Schedule", description: "View student examination assignments and schedules.", href: "/admin/schedules" },
      { title: "Student Performance", description: "Review all students and examination performance across Admin- and Examiner-assigned examinations.", href: "/admin/student-performance" },
    ],
  },
  "question-banks": {
    title: "Question Bank",
    description: "Browse all question banks stored in the platform and access the planned PDF question bank area.",
    items: [
      { title: "Question Banks", description: "View all existing question banks in the database, search and sort them, and inspect their full details. Read-only for Admins.", href: "/staff/question-banks" },
      { title: "PDF Question Banks", description: "Open the PDF question bank area. Its functionality will be added in the next stage.", href: "/admin/pdf-question-banks" },
    ],
  },
  examinations: {
    title: "Examinations",
    description: "Create, manage your own examinations, or view all examinations as an Admin.",
    items: [
      { title: "Create Examination", description: "Create a new examination and configure its question paper.", href: "/examiner/exams" },
      { title: "Manage Examinations", description: "Manage examinations created by the logged-in account.", href: "/staff/manage-exams" },
      { title: "All Examinations", description: "View all examinations created by Admins and Examiners. This section is read-only.", href: "/admin/exams" },
      { title: "Student Tracking", description: "View students and review their examination activity and performance.", href: "/admin/performance?from=examinations" },
    ],
  },
};

export default function AdminSectionPage() {
  const params = useParams<{ section: string }>();
  const router = useRouter();
  const [authorized, setAuthorized] = useState(false);
  const [role, setRole] = useState<"admin" | "examiner" | null>(null);
  const [loading, setLoading] = useState(true);
  const section = useMemo(() => sections[params.section], [params.section]);
  const dashboardHref = role === "examiner" ? "/examiner/dashboard" : "/admin/dashboard";
  const previousSectionHref = role === "examiner"
    ? dashboardHref
    : params.section === "admins" || params.section === "examiners" || params.section === "students"
      ? "/admin/sections/users"
      : dashboardHref;
  const previousSectionLabel = previousSectionHref === dashboardHref ? "Dashboard" : "User Management";
  const visibleItems = role === "examiner" && params.section === "examinations"
    ? section?.items.filter((item) => item.title !== "All Examinations") || []
    : section?.items || [];
  const sectionDescription = role === "examiner" && params.section === "examinations"
    ? "Create and manage examinations created by your account."
    : section?.description || "";

  useEffect(() => {
    async function verifySectionAccess() {
      const token = localStorage.getItem("examguard_access_token");
      if (!token) {
        router.replace("/login");
        return;
      }
      try {
        const response = await fetch(`${API_URL}/users/me`, {
          headers: { Authorization: `Bearer ${token}` },
          cache: "no-store",
        });
        if (!response.ok) {
          router.replace("/login");
          return;
        }
        const user = await response.json();
        const examinerAllowedSections = ["question-banks", "examinations"];
        if (
          user.role !== "admin" &&
          !(user.role === "examiner" && examinerAllowedSections.includes(params.section))
        ) {
          router.replace(user.role === "examiner" ? "/examiner/dashboard" : "/login");
          return;
        }
        setRole(user.role);
        setAuthorized(true);
      } catch {
        router.replace("/login");
      } finally {
        setLoading(false);
      }
    }
    verifySectionAccess();
  }, [router, params.section]);

  if (loading) {
    return <main className="flex min-h-screen items-center justify-center bg-slate-950 text-white">Loading section...</main>;
  }
  if (!authorized || !section) {
    return (
      <main className="min-h-screen bg-slate-950 px-6 py-12 text-white">
        <p>{section ? "Verifying administrator access..." : "Section not found."}</p>
        <Link href={dashboardHref} className="mt-4 inline-block text-blue-300">← Dashboard</Link>
      </main>
    );
  }

  return (
    <main className="min-h-screen bg-slate-950 text-white">
      <header className="border-b border-white/10 bg-slate-900">
        <div className="mx-auto flex max-w-7xl items-center justify-between gap-4 px-6 py-5">
          <div>
            <Link href={dashboardHref} className="text-2xl font-bold">ExamGuard <span className="text-blue-400">AI</span></Link>
            <p className="mt-1 text-sm text-slate-400">{role === "admin" ? "Administrator" : "Examiner"} / {section.title}</p>
          </div>
          <AdminSectionNavigation previousHref={previousSectionHref} previousLabel={previousSectionLabel} dashboardHref={dashboardHref} />
        </div>
      </header>
      <div className="mx-auto max-w-7xl px-6 py-10">
        <h1 className="text-3xl font-bold">{section.title}</h1>
        <p className="mt-2 text-slate-400">{sectionDescription}</p>
        <div className="mt-8 grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {visibleItems.map((item) => (
            <article key={item.href} className="rounded-xl border border-white/10 bg-slate-900 p-5">
              <h2 className="font-semibold">{item.title}</h2>
              <p className="mt-2 text-sm leading-6 text-slate-400">{item.description}</p>
              <Link href={item.href} className="mt-5 inline-flex min-h-12 w-fit items-center justify-center gap-2 rounded-lg bg-cyan-600 px-6 py-3 text-sm font-bold text-white shadow-sm transition hover:bg-cyan-500 focus:outline-none focus:ring-2 focus:ring-cyan-300 focus:ring-offset-2 focus:ring-offset-slate-900">View <span aria-hidden="true">→</span></Link>
              {item.related && item.related.length > 0 && (
                <div className="mt-4 space-y-3 border-t border-white/10 pt-3">
                  {item.related.map((related) => (
                    <div key={related.href}>
                      <p className="text-sm font-semibold text-slate-200">{related.title}</p>
                      <p className="mt-1 text-xs leading-5 text-slate-500">{related.description}</p>
                      <Link href={related.href} className="mt-5 inline-flex min-h-12 w-fit items-center justify-center gap-2 rounded-lg bg-cyan-600 px-6 py-3 text-sm font-bold text-white shadow-sm transition hover:bg-cyan-500 focus:outline-none focus:ring-2 focus:ring-cyan-300 focus:ring-offset-2 focus:ring-offset-slate-900">View <span aria-hidden="true">→</span></Link>
                    </div>
                  ))}
                </div>
              )}
            </article>
          ))}
        </div>
      </div>
    </main>
  );
}
