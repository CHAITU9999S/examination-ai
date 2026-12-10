"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { authService } from "@/services/authService";

const API_URL = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

interface Examiner {
  id: number;
  full_name: string;
  email: string;
  department?: string | null;
  role: "examiner";
  is_active: boolean;
}

const navigation = [
  {
    title: "Question Bank",
    description: "Create, view, edit, and manage your own question banks, and upload named PDF question banks.",
    href: "/examiner/question-banks",
  },
  {
    title: "Examinations",
    description: "Create and manage examinations created by your account.",
    href: "/staff/manage-exams",
  },
  {
    title: "Student Management",
    description: "Create and manage all student accounts across the institution, including activity and retained records.",
    href: "/examiner/students",
  },
  {
    title: "Student Tracking",
    description: "Track students assigned to examinations created by your account, including progress and evaluation status.",
    href: "/examiner/student-tracking",
  },
  {
    title: "Results",
    description: "Review submitted answers, evaluate examinations, and publish student results.",
    href: "/examiner/results",
  },
  {
    title: "Activity Logs",
    description: "Review your recorded actions together with student activity in examinations created by your account.",
    href: "/examiner/activity-logs",
  },
  {
    title: "Flagged Sessions",
    description: "Review flagged examinations created by your account, inspect proctoring evidence, and manage student access requests with a recorded reason.",
    href: "/staff/proctoring",
  },
  {
    title: "Account Management",
    description: "Manage your personal details, password, and login activity.",
    href: "/account/management",
  },
];

interface DashboardOverview {
  allQuestionBanks: number;
  myQuestionBanks: number;
  evaluationCompleted: number;
  myExaminations: number;
}

const emptyOverview: DashboardOverview = {
  allQuestionBanks: 0,
  myQuestionBanks: 0,
  evaluationCompleted: 0,
  myExaminations: 0,
};

export default function ExaminerDashboardPage() {
  const router = useRouter();
  const [examiner, setExaminer] = useState<Examiner | null>(null);
  const [overview, setOverview] = useState<DashboardOverview>(emptyOverview);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  const loadDashboard = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const token = localStorage.getItem("examguard_access_token");
      if (!token) {
        router.replace("/login");
        return;
      }

      const response = await fetch(`${API_URL}/users/me`, {
        method: "GET",
        headers: { Authorization: `Bearer ${token}` },
        cache: "no-store",
      });

      if (response.status === 401 || response.status === 403) {
        router.replace("/login");
        return;
      }
      if (!response.ok) {
        throw new Error("Unable to load examiner account information.");
      }

      const currentUser: Examiner = await response.json();
      if (currentUser.role !== "examiner") {
        router.replace("/login");
        return;
      }
      setExaminer(currentUser);

      // Load overview figures independently so one unavailable statistic does not
      // prevent the Examiner from opening the rest of the dashboard.
      const headers = { Authorization: `Bearer ${token}` };
      const [allBanksResponse, myBanksResponse, overviewResponse] = await Promise.all([
        fetch(`${API_URL}/question-banks/browse`, { headers, cache: "no-store" }),
        fetch(`${API_URL}/question-banks/`, { headers, cache: "no-store" }),
        fetch(`${API_URL}/exams/dashboard/overview`, { headers, cache: "no-store" }),
      ]);

      const [allBanksData, myBanksData, overviewData] = await Promise.all([
        allBanksResponse.ok ? allBanksResponse.json() : Promise.resolve([]),
        myBanksResponse.ok ? myBanksResponse.json() : Promise.resolve([]),
        overviewResponse.ok ? overviewResponse.json() : Promise.resolve({ evaluation_completed: 0 }),
      ]);

      setOverview({
        allQuestionBanks: Array.isArray(allBanksData) ? allBanksData.length : 0,
        myQuestionBanks: Array.isArray(myBanksData) ? myBanksData.length : 0,
        myExaminations: Number(overviewData?.my_examinations || 0),
        evaluationCompleted: Number(overviewData?.evaluation_completed || 0),
      });
    } catch (err) {
      setError(err instanceof Error ? err.message : "Unable to load examiner dashboard.");
    } finally {
      setLoading(false);
    }
  }, [router]);

  useEffect(() => {
    void loadDashboard();
  }, [loadDashboard]);

  function handleLogout() {
    authService.logout();
    router.replace("/login");
  }

  if (loading) {
    return (
      <main className="flex min-h-screen items-center justify-center bg-slate-950 text-white">
        <p className="text-slate-300">Loading examiner dashboard...</p>
      </main>
    );
  }

  return (
    <main className="eg-workspace eg-examiner-workspace min-h-screen bg-slate-950 text-white">
      <header className="eg-workspace-header sticky top-0 z-30">
        <div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-4 px-6 py-5">
          <div>
            <Link href="/" className="flex items-center gap-3 text-2xl font-bold">
              <span className="eg-role-mark">EG</span><span>ExamGuard <span className="text-teal-300">AI</span></span>
            </Link>
            <p className="mt-1 text-xs font-semibold uppercase tracking-[.16em] text-slate-500">Assessment Operations Console</p>
          </div>
          <button
            type="button"
            onClick={handleLogout}
            className="rounded-lg border border-red-400/30 px-4 py-2 text-sm font-semibold text-red-300 transition hover:bg-red-500/10"
          >
            Logout
          </button>
        </div>
      </header>

      <div className="mx-auto max-w-7xl px-6 py-10">
        <section aria-label="Examination Overview" className="mb-10">
          <div className="eg-workspace-hero mb-6">
            <p className="eg-role-kicker">EXAMINER WORKSPACE</p>
            <h1 className="eg-workspace-title">Examination operations</h1>
            <p className="eg-workspace-subtitle">Prepare assessments, coordinate candidate activity, evaluate submissions, and maintain examination integrity from one professional workspace.</p>
          </div>
          <h2 className="eg-section-heading mb-5">My Assessment Overview</h2>
          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
            {[
              { label: "All Question Banks", value: overview.allQuestionBanks, href: "/staff/question-banks", countColor: "text-cyan-300" },
              { label: "My Question Banks", value: overview.myQuestionBanks, href: "/examiner/question-banks", countColor: "text-emerald-300" },
              { label: "Examinations Created", value: overview.myExaminations, href: "/staff/manage-exams", countColor: "text-violet-300" },
              { label: "Evaluations Completed", value: overview.evaluationCompleted, href: "/examiner/results", countColor: "text-amber-300" },
            ].map((item) => (
              <Link key={item.label} href={item.href} aria-label={`View ${item.label} details`} className="eg-stat-card group block transition duration-200 hover:-translate-y-1 hover:border-cyan-400/40 hover:shadow-lg focus:outline-none focus:ring-2 focus:ring-cyan-300">
                <p className="text-sm text-slate-400 group-hover:text-cyan-200">{item.label} <span aria-hidden="true">↗</span></p>
                <p className={`mt-3 text-3xl font-bold tabular-nums ${item.countColor}`}>{item.value.toLocaleString()}</p>
              </Link>
            ))}
          </div>
          <p className="mt-3 text-xs text-slate-500">An evaluation is counted as completed only when results have been published for every currently assigned student in that examination.</p>
        </section>

        <section className="mb-10 rounded-xl border border-white/10 bg-slate-900/60 px-5 py-4">
          <p className="text-sm font-semibold text-slate-200">Signed in as {examiner?.full_name || "Examiner"}</p>
          {examiner?.department && (
            <p className="eg-workspace-subtitle">Department: {examiner.department}</p>
          )}
        </section>

        {error && (
          <div role="alert" className="mb-8 rounded-xl border border-red-500/30 bg-red-500/10 px-5 py-4 text-sm text-red-300">
            {error}
          </div>
        )}

        <section aria-label="Available sections">
          <h2 className="eg-section-heading mb-5">Assessment Tools & Reviews</h2>
          <div className="grid gap-5 sm:grid-cols-2">
            {navigation.map((item) => (
              <article
                key={item.href}
                className="eg-dashboard-card group flex min-h-52 flex-col p-6 transition"
              >
                <h2 className="text-lg font-bold transition group-hover:text-blue-400">
                  {item.title}
                </h2>
                <p className="mt-3 flex-1 text-sm leading-6 text-slate-400">{item.description}</p>
                <Link
                  href={item.href}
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
