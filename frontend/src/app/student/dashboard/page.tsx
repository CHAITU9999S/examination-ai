"use client";

import { useCallback, useEffect, useMemo, useState, type ReactNode } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { formatISTDateTime } from "@/lib/utils";
import { authService } from "@/services/authService";

const API_URL = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";
const TWELVE_HOURS = 12 * 60 * 60 * 1000;
interface Student { id: number; full_name: string; email: string; role: string; }
interface StudentPerformance {
  assigned_examinations: number; available_examinations: number; upcoming_examinations: number; unscheduled_examinations: number;
  completed_examinations: number; expired_examinations: number; published_results: number;
  average_percentage: number | null; highest_percentage: number | null; total_obtained_marks: number;
}
interface QuestionGroup {
  difficulty: string; question_type: string; count: number;
  marks_per_question: number; negative_marks_per_question: number;
  question_time_limit_seconds?: number | null;
}
interface Exam {
  id: number; title: string; subject?: string | null; creator_name: string;
  creator_role?: string | null; assigned_by_name?: string | null; assigned_by_role?: string | null; duration_minutes: number | null; total_questions: number;
  question_breakdown: QuestionGroup[]; maximum_marks: number; negative_marking: boolean;
  total_possible_negative_marks: number; randomize_questions: boolean; proctoring_enabled: boolean;
  start_time?: string | null; end_time?: string | null; instructions: string[];
  session_id?: number | null; session_status?: string | null; is_paused: boolean;
  is_pending: boolean; is_in_progress: boolean; can_start: boolean;
  category: "available" | "upcoming" | "unscheduled" | "completed" | "expired";
  submitted_at?: string | null; result_published: boolean;
  obtained_marks?: number | null; negative_marks?: number | null;
  result_total_marks?: number | null; percentage?: number | null; grade?: string | null;
}
function formatDate(value?: string | null) {
  if (!value) return "Not scheduled";
  return formatISTDateTime(value, "—");
}
function expiringSoon(exam: Exam) {
  if (exam.category !== "available" || !exam.end_time) return false;
  const remaining = new Date(exam.end_time).getTime() - Date.now();
  return remaining > 0 && remaining <= TWELVE_HOURS;
}
function sortByDate(items: Exam[], field: "start_time" | "end_time" | "submitted_at", direction: "asc" | "desc") {
  return [...items].sort((a, b) => {
    const av = a[field] ? new Date(a[field] as string).getTime() : (direction === "asc" ? Number.MAX_SAFE_INTEGER : 0);
    const bv = b[field] ? new Date(b[field] as string).getTime() : (direction === "asc" ? Number.MAX_SAFE_INTEGER : 0);
    return direction === "asc" ? av - bv : bv - av;
  });
}
function ExamCard({ exam, action }: { exam: Exam; action: ReactNode }) {
  return (
    <article className="eg-dashboard-card p-6">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div><h3 className="text-lg font-bold">{exam.title}</h3><p className="mt-1 text-sm text-slate-400">{exam.subject || "Subject not specified"}</p></div>
        <div className="flex flex-wrap gap-2">
          {expiringSoon(exam) && <span className="rounded-full bg-amber-500/10 px-3 py-1 text-xs text-amber-300">Expiring Soon</span>}
          {exam.is_pending && <span className="rounded-full bg-amber-500/10 px-3 py-1 text-xs text-amber-300">Pending</span>}
          {exam.is_in_progress && <span className="rounded-full bg-blue-500/10 px-3 py-1 text-xs text-blue-300">In Progress</span>}
          {!expiringSoon(exam) && !exam.is_pending && !exam.is_in_progress && <span className="rounded-full bg-blue-500/10 px-3 py-1 text-xs capitalize text-blue-300">{exam.category}</span>}
        </div>
      </div>
      <div className="mt-5 grid gap-3 text-sm sm:grid-cols-2">
        <p><span className="text-slate-500">Created by:</span> {exam.creator_name} {exam.creator_role ? "(" + exam.creator_role + ")" : ""}</p>
        <p><span className="text-slate-500">Assigned by:</span> {exam.assigned_by_name || "Unknown"} {exam.assigned_by_role ? "(" + exam.assigned_by_role + ")" : ""}</p>
        <p><span className="text-slate-500">Duration:</span> {exam.duration_minutes == null ? "Question timers only" : `${exam.duration_minutes} minutes`}</p>
        <p><span className="text-slate-500">Questions:</span> {exam.total_questions}</p>
        <p><span className="text-slate-500">Maximum marks:</span> {exam.maximum_marks}</p>
        <p><span className="text-slate-500">Starts:</span> {formatDate(exam.start_time)}</p>
        <p><span className="text-slate-500">Ends:</span> {formatDate(exam.end_time)}</p>
        <p><span className="text-slate-500">Negative marking:</span> {exam.negative_marking ? "Enabled (maximum penalty " + exam.total_possible_negative_marks + ")" : "Disabled"}</p>
        <p><span className="text-slate-500">Question order:</span> {exam.randomize_questions ? "Randomized" : "Configured order"}</p>
        <p><span className="text-slate-500">AI proctoring:</span> {exam.proctoring_enabled ? "Enabled" : "Disabled"}</p>
      </div>
      {exam.question_breakdown.length > 0 && <div className="mt-5 rounded-xl border border-white/10 bg-slate-800/60 p-4">
        <h4 className="text-sm font-semibold">Question type and difficulty</h4>
        <div className="mt-3 flex flex-wrap gap-2">{exam.question_breakdown.map((group, index) =>
          <span key={index} className="rounded-lg bg-slate-700 px-3 py-2 text-xs text-slate-200">
            {group.question_type.replaceAll("_", " ")} · {group.difficulty} · {group.count} × {group.marks_per_question} marks{exam.negative_marking && group.negative_marks_per_question > 0 ? " · −" + group.negative_marks_per_question + " each" : ""}
          </span>)}</div>
        {exam.question_breakdown.some(group => group.question_time_limit_seconds) && <p className="mt-3 text-xs text-slate-400">
          Per-question time limits: {exam.question_breakdown.filter(group => group.question_time_limit_seconds).map(group =>
            group.question_type + " (" + group.difficulty + "): " + group.question_time_limit_seconds + "s").join("; ")}
        </p>}
      </div>}
      {exam.instructions.length > 0 && <div className="mt-5 rounded-xl border border-blue-400/20 bg-blue-500/5 p-4">
        <h4 className="text-sm font-semibold text-blue-200">Instructions from examination creator</h4>
        <ul className="mt-2 list-inside list-disc space-y-1 text-sm text-slate-300">
          {exam.instructions.map((instruction, index) => <li key={index}>{instruction}</li>)}
        </ul>
      </div>}
      {exam.category === "completed" && <div className="mt-5 rounded-xl border border-white/10 bg-slate-800/60 p-4">
        {exam.result_published ? <>
          <p className="text-sm font-semibold text-emerald-300">Result Published</p>
          <div className="mt-3 grid gap-2 text-sm sm:grid-cols-2">
            <p>Obtained marks: <strong>{exam.obtained_marks ?? "—"}</strong></p>
            <p>Negative marks: <strong>{exam.negative_marks ?? "0"}</strong></p>
            <p>Total marks: <strong>{exam.result_total_marks ?? exam.maximum_marks}</strong></p>
            <p>Grade: <strong>{exam.grade || "—"}</strong></p>
          </div>
        </> : <p className="text-sm font-semibold text-amber-300">Result Not Declared</p>}
        {exam.session_id && <Link href={"/student/results/" + exam.session_id} className="mt-3 inline-block text-sm font-semibold text-blue-300 hover:text-blue-200">View detailed performance →</Link>}
      </div>}
      <div className="mt-6">{action}</div>
    </article>
  );
}
export default function StudentDashboardPage() {
  const router = useRouter();
  const [student, setStudent] = useState<Student | null>(null);
  const [exams, setExams] = useState<Exam[]>([]);
  const [performance, setPerformance] = useState<StudentPerformance | null>(null);
  const [loading, setLoading] = useState(true);
  const [startingExamId, setStartingExamId] = useState<number | null>(null);
  const [error, setError] = useState("");
  const getHeaders = useCallback(() => {
    const token = localStorage.getItem("examguard_access_token");
    if (!token) { router.replace("/login"); return null; }
    return { Authorization: "Bearer " + token, "Content-Type": "application/json" };
  }, [router]);
  const loadDashboard = useCallback(async () => {
    setLoading(true); setError("");
    try {
      const headers = getHeaders(); if (!headers) return;
      const responses = await Promise.all([
        fetch(API_URL + "/users/me", { headers, cache: "no-store" }),
        fetch(API_URL + "/exams/student-overview", { headers, cache: "no-store" }),
      ]);
      const profileResponse = responses[0]; const overviewResponse = responses[1];
      if ([profileResponse.status, overviewResponse.status].some(value => value === 401 || value === 403)) { router.replace("/login"); return; }
      if (!profileResponse.ok) throw new Error("Unable to load student profile.");
      if (!overviewResponse.ok) {
        const data = await overviewResponse.json().catch(() => ({}));
        throw new Error(data.detail || "Unable to load your examinations.");
      }
      const profile = await profileResponse.json(); const overview = await overviewResponse.json();
      if (profile.role !== "student") { router.replace("/login"); return; }
      if (!Array.isArray(overview.examinations)) throw new Error("Unexpected examination data returned by the server.");
      setStudent(profile); setExams(overview.examinations);
      setPerformance(overview.performance && typeof overview.performance === "object" ? overview.performance : null);
    } catch (err) { setError(err instanceof Error ? err.message : "Unable to load dashboard."); }
    finally { setLoading(false); }
  }, [getHeaders, router]);
  useEffect(() => { loadDashboard(); }, [loadDashboard]);
  function logout() {
    authService.logout();
    router.replace("/login");
  }
  const available = useMemo(() => sortByDate(exams.filter(exam => exam.category === "available"), "start_time", "asc"), [exams]);
  const upcoming = useMemo(() => sortByDate(exams.filter(exam => exam.category === "upcoming"), "start_time", "asc"), [exams]);
  const unscheduled = useMemo(() => sortByDate(exams.filter(exam => exam.category === "unscheduled"), "start_time", "asc"), [exams]);
  const completed = useMemo(() => sortByDate(exams.filter(exam => exam.category === "completed"), "start_time", "asc"), [exams]);
  const expired = useMemo(() => sortByDate(exams.filter(exam => exam.category === "expired"), "start_time", "asc"), [exams]);
  async function startExam(exam: Exam) {
    if (startingExamId !== null) return;
    setError("");
    if (!exam.can_start) {
      setError(exam.start_time && Date.now() < new Date(exam.start_time).getTime() ? "This examination has not started yet." : "This examination is no longer available to start.");
      return;
    }
    setStartingExamId(exam.id);
    try {
      const headers = getHeaders(); if (!headers) return;
      const response = await fetch(API_URL + "/exam-sessions/start/" + exam.id, { method: "POST", headers });
      const data = await response.json().catch(() => ({}));
      if (response.status === 401 || response.status === 403) { router.replace("/login"); return; }
      if (!response.ok) throw new Error(data.detail || "Unable to start or resume this examination.");
      const sessionId = data.session_id ?? data.id;
      const examToken = data.access_token ?? data.exam_token ?? data.exam_access_token ?? data.token;
      if (!sessionId || !examToken || !data.refresh_token) throw new Error("The server did not return secure examination session credentials.");
      sessionStorage.setItem("examguard_exam_token_" + sessionId, examToken);
      sessionStorage.setItem("examguard_exam_refresh_" + sessionId, data.refresh_token);
      sessionStorage.setItem("examguard_active_exam_session", String(sessionId));
      sessionStorage.setItem("examguard_exam_id_" + sessionId, String(data.exam_id ?? exam.id));
      router.push("/student/exam/" + sessionId);
    } catch (err) { setError(err instanceof Error ? err.message : "Unable to start examination."); }
    finally { setStartingExamId(null); }
  }
  const section = (title: string, count: number, description: string, slug: string, countColor: string) => (
    <Link key={slug} href={"/student/dashboard/examinations/" + slug} aria-label={"View " + title} className="group block rounded-2xl border border-white/10 bg-slate-900 p-6 transition duration-200 hover:-translate-y-1 hover:border-cyan-400/40 hover:shadow-lg focus:outline-none focus:ring-2 focus:ring-cyan-300">
      <div className="flex items-start justify-between gap-4">
        <div>
          <h2 className="text-lg font-bold">{title}</h2>
          <p className="mt-2 text-sm text-slate-400">{description}</p>
          <p className={`mt-4 text-3xl font-bold tabular-nums ${countColor}`}>{count}</p>
          <p className="text-xs text-slate-500">Examinations</p>
        </div>
        <span aria-hidden="true" className="inline-flex min-h-11 min-w-11 items-center justify-center rounded-lg border border-cyan-400/40 bg-cyan-500/10 text-cyan-200 transition group-hover:bg-cyan-500/20">
          <svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" className="h-5 w-5">
            <path strokeLinecap="round" strokeLinejoin="round" d="M2.5 12s3.5-6 9.5-6 9.5 6 9.5 6-3.5 6-9.5 6-9.5-6-9.5-6Z" />
            <circle cx="12" cy="12" r="2.5" />
          </svg>
          <span className="sr-only">View section</span>
        </span>
      </div>
    </Link>
  );
  return (
    <main className="eg-workspace eg-student-workspace min-h-screen bg-slate-950 text-white">
      <header className="eg-workspace-header sticky top-0 z-30"><div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-4 px-6 py-5">
        <div><Link href="/student/dashboard" className="flex items-center gap-3 text-2xl font-bold"><span className="eg-role-mark">EG</span><span>ExamGuard <span className="text-teal-300">AI</span><span className="mt-1 block text-xs font-semibold uppercase tracking-[.16em] text-slate-500">Candidate Examination Portal</span></span></Link></div>
        <div className="flex flex-wrap items-center gap-3"><Link href="/student/results" className="rounded-lg border border-cyan-400/35 bg-cyan-500/10 px-4 py-2 text-sm font-semibold text-cyan-200 transition hover:border-cyan-300/60 hover:bg-cyan-500/20 focus:outline-none focus:ring-2 focus:ring-cyan-300">Results</Link>
          <Link href="/account/management" className="rounded-lg border border-white/20 px-4 py-2 text-sm hover:bg-white/10">Account Management</Link>
          <button type="button" onClick={logout} className="rounded-lg border border-red-400/30 px-4 py-2 text-sm text-red-300 hover:bg-red-500/10">Logout</button></div>
      </div></header>
      <div className="mx-auto max-w-7xl px-6 py-10">
        {loading ? <p className="py-16 text-center text-slate-400">Loading your dashboard...</p> : <>
          <section className="eg-workspace-hero">
            <p className="eg-role-kicker">CANDIDATE WORKSPACE</p>
            <h1 className="eg-workspace-title">Examination desk</h1>
            <p className="eg-workspace-subtitle">Welcome, {student?.full_name || "Candidate"}. Review your examination schedule, enter available assessments, and track published outcomes.</p>
            {student && <div className="mt-5 rounded-xl border border-white/10 bg-slate-900/65 p-5"><p className="font-semibold">{student.full_name}</p><p className="mt-1 text-sm text-slate-400">{student.email}</p><p className="mt-1 text-xs capitalize text-blue-400">{student.role}</p></div>}
          </section>
          {error && <div role="alert" className="mt-6 rounded-xl border border-red-500/30 bg-red-500/10 px-5 py-4 text-sm text-red-300">{error}</div>}
          <section className="mt-8">
            <h2 className="eg-section-heading mb-4 mt-8">My Performance Overview</h2>
            <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
              <div className="rounded-2xl border border-cyan-400/20 bg-cyan-500/5 p-5">
                <p className="text-sm text-cyan-200">Assigned examinations</p>
                <p className="mt-2 text-3xl font-bold tabular-nums">{performance?.assigned_examinations ?? exams.length}</p>
                <p className="mt-1 text-xs text-slate-400">All assigned schedules</p>
              </div>
              <div className="rounded-2xl border border-emerald-400/20 bg-emerald-500/5 p-5">
                <p className="text-sm text-emerald-200">Published results</p>
                <p className="mt-2 text-3xl font-bold tabular-nums">{performance?.published_results ?? exams.filter(exam => exam.result_published).length}</p>
                <p className="mt-1 text-xs text-slate-400">Results available to you</p>
              </div>
              <div className="rounded-2xl border border-violet-400/20 bg-violet-500/5 p-5">
                <p className="text-sm text-violet-200">Average percentage</p>
                <p className="mt-2 text-3xl font-bold tabular-nums">{performance?.average_percentage == null ? "—" : performance.average_percentage.toFixed(2) + "%"}</p>
                <p className="mt-1 text-xs text-slate-400">Published results only</p>
              </div>
              <div className="rounded-2xl border border-amber-400/20 bg-amber-500/5 p-5">
                <p className="text-sm text-amber-200">Highest percentage</p>
                <p className="mt-2 text-3xl font-bold tabular-nums">{performance?.highest_percentage == null ? "—" : performance.highest_percentage.toFixed(2) + "%"}</p>
                <p className="mt-1 text-xs text-slate-400">Best published result</p>
              </div>
            </div>
            <div className="mt-4 grid gap-3 sm:grid-cols-5">
              {[
                ["Available", performance?.available_examinations ?? available.length, "text-emerald-300"],
                ["Upcoming", performance?.upcoming_examinations ?? upcoming.length, "text-sky-300"],
                ["Unscheduled", performance?.unscheduled_examinations ?? unscheduled.length, "text-cyan-300"],
                ["Completed", performance?.completed_examinations ?? completed.length, "text-violet-300"],
                ["Expired", performance?.expired_examinations ?? expired.length, "text-amber-300"],
              ].map(([label, count, color]) => <div key={label} className="rounded-xl border border-white/10 bg-slate-900 px-4 py-3">
                <p className="text-sm text-slate-400">{label}</p><p className={"mt-1 text-2xl font-bold " + color}>{count}</p>
              </div>)}
            </div>
          </section>
          <section className="mt-8">
            <h2 className="eg-section-heading mb-4 mt-8">My Examination Schedule</h2>
            <div className="grid gap-4 sm:grid-cols-2">
              {section("Available Examinations", available.length, "Scheduled examinations you can start or resume.", "available", "text-emerald-300")}
              {section("Upcoming Examinations", upcoming.length, "Scheduled examinations that have not reached their opening time.", "upcoming", "text-sky-300")}
              {section("Unscheduled Examinations", unscheduled.length, "Published examinations waiting for the examiner to set a schedule.", "unscheduled", "text-cyan-300")}
              {section("Completed Examinations", completed.length, "Examinations you have submitted.", "completed", "text-violet-300")}
              {section("Unattempted / Expired Examinations", expired.length, "Examinations whose schedule ended without a completed submission.", "expired", "text-amber-300")}
            </div>
          </section>
        </>}
      </div>
    </main>
  );
}
