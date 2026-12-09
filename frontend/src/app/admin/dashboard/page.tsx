
"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { authService } from "@/services/authService";

const API_URL =
  process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

interface User {
  id: number;
  full_name: string;
  email: string;
  role: string;
  is_active: boolean;
}

interface Statistics {
  total_users: number;
  total_students: number;
  total_examiners: number;
  total_admins: number;
  active_users: number;
  inactive_users: number;
  total_exams: number;
}

interface NavigationItem {
  title: string;
  description: string;
  href: string;
}

interface NavigationGroup {
  title: string;
  description: string;
  slug: string;
  href?: string;
  items: NavigationItem[];
}

const navigationGroups: NavigationGroup[] = [
  {
    title: "User Management",
    description: "Create accounts, manage user status, review platform activity, and retained records.",
    slug: "users",
    items: [
      { title: "Creation", description: "Create Admin, Examiner, and Student accounts.", href: "/admin/users?view=create" },
      { title: "User Management", description: "View account status and activate, deactivate, or delete users.", href: "/admin/users?view=manage" },
      { title: "Activity Logs", description: "Review platform activity across user roles in chronological order.", href: "/admin/activity-logs" },
      { title: "Retained Data", description: "Review preserved examinations, submissions, and audit records.", href: "/admin/retained-data" },
    ],
  },
  {
    title: "Question Bank",
    description: "View all question banks stored in the database and access PDF question banks.",
    slug: "question-banks",
    items: [
      { title: "Question Banks", description: "Search, sort, and view details of all existing question banks. Admin access is read-only.", href: "/staff/question-banks" },
      { title: "PDF Question Banks", description: "Open the PDF question bank area for the upcoming functionality.", href: "/admin/pdf-question-banks" },
    ],
  },
  {
    title: "Examinations",
    description: "View and manage examinations, grade answers, publish results, and review proctoring.",
    slug: "examinations",
    items: [
      { title: "Create Examination", description: "Create a new examination and configure its question paper.", href: "/examiner/exams" },
      { title: "Manage Examinations", description: "Manage examinations created by the logged-in account.", href: "/staff/manage-exams" },
      { title: "Examinations", description: "View all examinations created by Admins and Examiners.", href: "/admin/exams" },
      { title: "Student Tracking", description: "View students and examinations assigned by your account.", href: "/admin/performance?from=examinations" },
      { title: "Proctoring Review", description: "Review flagged sessions, proctoring events, and the separate pause and resume history.", href: "/staff/proctoring" },
      { title: "Unblock Examination", description: "Review blocked student attempts, examine their proctoring reports, and grant or deny access.", href: "/staff/unblock-exams" },
    ],
  },
  {
    title: "Proctoring Review",
    description: "Review suspicious activity and pause/resume records for examinations created by your account.",
    slug: "proctoring-review",
    href: "/staff/proctoring",
    items: [],
  },
  {
    title: "Unblock Examination",
    description: "Review blocked examination attempts, inspect the shared proctoring report, and decide whether candidates may resume.",
    slug: "unblock-examination",
    href: "/staff/unblock-exams",
    items: [],
  },
  {
    title: "Results",
    description: "Review submitted answers, evaluate examinations, and publish results for examinations you created.",
    slug: "results",
    href: "/examiner/results",
    items: [],
  },
  {
    title: "Account Management",
    description: "Manage your personal details, password, and recent login history.",
    slug: "account-management",
    href: "/account/management",
    items: [],
  },
];

export default function AdminDashboardPage() {
  const router = useRouter();

  const [user, setUser] = useState<User | null>(null);
  const [statistics, setStatistics] = useState<Statistics | null>(null);
  const [questionBankCount, setQuestionBankCount] = useState<number | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  useEffect(() => {
    async function loadDashboard() {
      const token = localStorage.getItem("examguard_access_token");

      if (!token) {
        router.replace("/login");
        return;
      }

      try {
        const headers = {
          Authorization: `Bearer ${token}`,
          "Content-Type": "application/json",
        };

        const userResponse = await fetch(`${API_URL}/users/me`, {
          headers,
        });

        if (!userResponse.ok) {
          throw new Error("Unable to verify your account.");
        }

        const currentUser: User = await userResponse.json();

        if (currentUser.role !== "admin") {
          router.replace("/login");
          return;
        }

        setUser(currentUser);

        // These dashboard summaries are independent, so request them together.
        const [statsResponse, banksResponse] = await Promise.all([
          fetch(`${API_URL}/admin/dashboard`, { headers, cache: "no-store" }),
          fetch(`${API_URL}/question-banks/browse`, { headers, cache: "no-store" }),
        ]);

        if (statsResponse.ok) {
          const statsData = await statsResponse.json();
          setStatistics(statsData);
        } else if (statsResponse.status === 404) {
          setStatistics(null);
          setError(
            "Dashboard statistics endpoint is not available yet. You can still use the management pages."
          );
        } else {
          throw new Error("Unable to load dashboard statistics.");
        }

        if (banksResponse.ok) {
          const banksData = await banksResponse.json();
          setQuestionBankCount(Array.isArray(banksData) ? banksData.length : 0);
        }
      } catch (err) {
        setError(
          err instanceof Error
            ? err.message
            : "Unable to load the dashboard."
        );
      } finally {
        setLoading(false);
      }
    }

    loadDashboard();
  }, [router]);

  function handleLogout() {
    authService.logout();
    router.replace("/login");
  }

  const statisticCards = [
    { label: "Total Users", value: statistics?.total_users, countColor: "text-blue-300" },
    { label: "Students", value: statistics?.total_students, countColor: "text-emerald-300" },
    { label: "Examiners", value: statistics?.total_examiners, countColor: "text-violet-300" },
    { label: "Administrators", value: statistics?.total_admins, countColor: "text-amber-300" },
    { label: "Active Users", value: statistics?.active_users, countColor: "text-green-300" },
    { label: "Inactive Users", value: statistics?.inactive_users, countColor: "text-rose-300" },
    { label: "Examinations", value: statistics?.total_exams, countColor: "text-cyan-300" },
    { label: "Question Banks", value: questionBankCount ?? undefined, countColor: "text-fuchsia-300" },
  ];

  if (loading) {
    return (
      <main className="flex min-h-screen items-center justify-center bg-slate-950 text-white">
        <p className="text-slate-300">Loading administrator dashboard...</p>
      </main>
    );
  }

  return (
    <main className="eg-workspace eg-admin-workspace min-h-screen bg-slate-950 text-white">
      <header className="eg-workspace-header sticky top-0 z-30">
        <div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-4 px-6 py-5">
          <div>
            <Link href="/" className="flex items-center gap-3 text-2xl font-bold">
              <span className="eg-role-mark">EG</span><span>ExamGuard <span className="text-teal-300">AI</span></span>
            </Link>
            <p className="mt-1 text-sm text-slate-400">
              Institutional Control Centre
            </p>
          </div>
          <button
            onClick={handleLogout}
            className="rounded-lg border border-red-400/30 px-4 py-2 text-sm font-semibold text-red-300 transition hover:bg-red-500/10"
          >
            Logout
          </button>
        </div>
      </header>

      <div className="mx-auto max-w-7xl px-6 py-10">
        <section className="eg-workspace-hero mb-10">
          <p className="eg-role-kicker">INSTITUTIONAL ADMINISTRATION</p>
          <h1 className="eg-workspace-title">Platform oversight</h1>
          <p className="eg-workspace-subtitle">Welcome, {user?.full_name || "Administrator"}. Oversee institutional accounts, examination operations, security controls, and platform-wide activity.</p>
        </section>

        {error && (
          <div
            role="alert"
            className="mb-8 rounded-xl border border-amber-500/30 bg-amber-500/10 px-5 py-4 text-sm text-amber-300"
          >
            {error}
          </div>
        )}

        <section className="mb-12">
          <h2 className="mb-5 text-xl font-extrabold tracking-tight text-white">Institutional Overview</h2>
          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
            {statisticCards.map((card) => (
              <article
                key={card.label}
                className="eg-stat-card"
              >
                <p className="text-sm text-slate-400">{card.label}</p>
                <p className={`mt-3 text-3xl font-bold tabular-nums ${card.countColor}`}>
                  {card.value === undefined ? "—" : card.value.toLocaleString()}
                </p>
              </article>
            ))}
          </div>
        </section>

        <section>
          <h2 className="mb-5 text-xl font-extrabold tracking-tight text-white">Control & Operations</h2>
          <div className="grid gap-4 sm:grid-cols-2">
            {navigationGroups.map((group) => (
              <article
                key={group.slug}
                className="eg-dashboard-card group flex min-h-52 flex-col p-6 transition duration-200 hover:-translate-y-1 hover:shadow-xl"
              >
                <h3 className="text-xl font-bold transition group-hover:text-blue-400">{group.title}</h3>
                <p className="mt-2 flex-1 text-sm leading-6 text-slate-400">{group.description}</p>
                <Link
                  href={group.href || `/admin/sections/${group.slug}`}
                  className="mt-5 inline-flex min-h-12 w-fit items-center justify-center gap-2 rounded-lg bg-cyan-600 px-6 py-3 text-sm font-bold text-white shadow-sm transition hover:bg-cyan-500 focus:outline-none focus:ring-2 focus:ring-cyan-300 focus:ring-offset-2 focus:ring-offset-slate-900"
                >
                  View <span aria-hidden="true">→</span>
                </Link>
              </article>
            ))}
          </div>
        </section>
      </div>
    </main>
  );
}
