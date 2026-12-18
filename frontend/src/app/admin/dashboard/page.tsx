
"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { authService } from "@/services/authService";
import WelcomeGreeting from "@/components/WelcomeGreeting";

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
  total_sessions: number;
  upcoming_exams: number;
  ongoing_exams: number;
  completed_exams: number;
  flagged_sessions: number;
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
    description: "Create accounts, manage account status, and review retained records. Platform activity logs are available as a separate main-dashboard section.",
    slug: "users",
    items: [
      { title: "Creation", description: "Create Admin, Examiner, and Student accounts.", href: "/admin/users?view=create" },
      { title: "User Management", description: "View account status and activate, deactivate, or delete users.", href: "/admin/users?view=manage" },
      { title: "Retained Data", description: "Review preserved examinations, submissions, and audit records.", href: "/admin/retained-data" },
    ],
  },
  {
    title: "Activity Logs",
    description: "Review platform activity across Admin, Examiner, and Student accounts.",
    slug: "activity-logs",
    href: "/admin/activity-logs",
    items: [],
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
    title: "Track Users",
    description: "Track student progress, examiner work, and every examination across the platform.",
    slug: "track-users",
    items: [
      { title: "Student", description: "View each student's complete examination history, evaluation status, and reports.", href: "/admin/track-users/students" },
      { title: "Examiner", description: "Review examiner-created examinations, question banks, and evaluation progress.", href: "/admin/track-users/examiners" },
      { title: "Examinations", description: "Track all examinations by schedule, creator, and assigned-student progress.", href: "/admin/exams" },
    ],
  },
  {
    title: "Flagged Sessions",
    description: "Review examination sessions flagged for blocking, tab switching, camera, face, gaze, and other suspicious activity.",
    slug: "flagged-sessions",
    href: "/staff/proctoring",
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
  const [pdfQuestionBankCount, setPdfQuestionBankCount] = useState<number | null>(null);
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

        // Profile verification and independent dashboard summaries can run together.
        const [userResponse, statsResponse, banksResponse, pdfBanksResponse] = await Promise.all([
          fetch(`${API_URL}/users/me`, { headers, cache: "no-store" }),
          fetch(`${API_URL}/admin/dashboard`, { headers, cache: "no-store" }),
          fetch(`${API_URL}/question-banks/browse`, { headers, cache: "no-store" }),
          fetch(`${API_URL}/question-banks/pdf/browse`, { headers, cache: "no-store" }),
        ]);

        if (userResponse.status === 401 || userResponse.status === 403) {
          router.replace("/login");
          return;
        }
        if (!userResponse.ok) {
          throw new Error("Unable to verify your account.");
        }

        const currentUser: User = await userResponse.json();

        if (currentUser.role !== "admin") {
          router.replace("/login");
          return;
        }

        setUser(currentUser);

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
        if (pdfBanksResponse.ok) {
          const pdfBanksData = await pdfBanksResponse.json();
          setPdfQuestionBankCount(Array.isArray(pdfBanksData) ? pdfBanksData.length : 0);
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

  const statisticGroups = [
    { label: "Accounts", value: statistics?.total_users, color: "text-sky-300", href: "/admin/users?view=manage", items: [
      { label: "Students", value: statistics?.total_students, color: "text-emerald-300", href: "/admin/track-users/students" },
      { label: "Examiners", value: statistics?.total_examiners, color: "text-violet-300", href: "/admin/track-users/examiners" },
      { label: "Administrators", value: statistics?.total_admins, color: "text-amber-300", href: "/admin/users?view=manage" },
      { label: "Active", value: statistics?.active_users, color: "text-green-300", href: "/admin/users?view=manage&status=active" },
      { label: "Inactive", value: statistics?.inactive_users, color: "text-rose-300", href: "/admin/users?view=manage&status=inactive" },
    ] },
    { label: "Examinations", value: statistics?.total_exams, color: "text-cyan-300", href: "/admin/exams", items: [
      { label: "Upcoming", value: statistics?.upcoming_exams, color: "text-sky-300", href: "/admin/exams?status=upcoming" },
      { label: "Ongoing", value: statistics?.ongoing_exams, color: "text-emerald-300", href: "/admin/exams?status=ongoing" },
      { label: "Completed", value: statistics?.completed_exams, color: "text-indigo-300", href: "/admin/exams?status=completed" },
    ] },
    { label: "Sessions", value: statistics?.total_sessions, color: "text-orange-300", href: "/admin/exams", items: [
      { label: "Flagged sessions", value: statistics?.flagged_sessions, color: "text-rose-300", href: "/staff/proctoring" },
    ] },
    { label: "Question Banks & PDFs", value: questionBankCount === null && pdfQuestionBankCount === null ? undefined : (questionBankCount ?? 0) + (pdfQuestionBankCount ?? 0), color: "text-fuchsia-300", href: "/staff/question-banks", items: [
      { label: "Question banks", value: questionBankCount ?? undefined, color: "text-fuchsia-300", href: "/staff/question-banks" },
      { label: "PDF files", value: pdfQuestionBankCount ?? undefined, color: "text-purple-300", href: "/admin/pdf-question-banks" },
    ] },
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
          <WelcomeGreeting role="Admin" name={user?.full_name || "Administrator"} />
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
          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
            {statisticGroups.map((group) => (
              <article key={group.label} className="eg-stat-card group flex flex-col p-5 transition duration-200 hover:-translate-y-1 hover:shadow-lg">
                <Link href={group.href} className="block rounded-lg focus:outline-none focus:ring-2 focus:ring-cyan-300">
                  <p className="text-sm font-semibold text-slate-300">{group.label} <span aria-hidden="true">↗</span></p>
                  <p className={`mt-2 text-3xl font-bold tabular-nums ${group.color}`}>{group.value === undefined ? "—" : group.value.toLocaleString()}</p>
                </Link>
                <div className="mt-4 grid grid-cols-2 gap-2 border-t border-white/10 pt-3">
                  {group.items.map((item) => (
                    <Link key={item.label} href={item.href} className="rounded-lg bg-slate-950/40 px-2.5 py-2 transition hover:bg-white/10 focus:outline-none focus:ring-2 focus:ring-cyan-300">
                      <span className="block text-xs text-slate-400">{item.label}</span>
                      <span className={`mt-1 block text-lg font-semibold tabular-nums ${item.color}`}>{item.value === undefined ? "—" : item.value.toLocaleString()}</span>
                    </Link>
                  ))}
                </div>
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
