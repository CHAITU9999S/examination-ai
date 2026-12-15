"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { formatISTDateTime } from "@/lib/utils";

const API_URL = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";
type Category = "available" | "upcoming" | "unscheduled" | "completed" | "expired";
type StudentBlockDetails = { blocked: boolean; exam_title?: string; activity_type?: string; reason?: string; creator?: { name?: string; email?: string | null } };
interface Exam {
  id: number;
  title: string;
  subject?: string | null;
  creator_name: string;
  creator_role?: string | null;
  assigned_by_name?: string | null;
  assigned_by_role?: string | null;
  duration_minutes: number | null;
  total_questions: number;
  maximum_marks: number;
  start_time?: string | null;
  end_time?: string | null;
  session_id?: number | null;
  session_status?: string | null;
  is_pending: boolean;
  is_in_progress: boolean;
  can_start: boolean;
  category: Category;
  submitted_at?: string | null;
  result_published: boolean;
  obtained_marks?: number | null;
  result_total_marks?: number | null;
  grade?: string | null;
}
const sections: Record<Category, { title: string; description: string }> = {
  available: { title: "Available Examinations", description: "Scheduled examinations you can start or resume." },
  upcoming: { title: "Upcoming Examinations", description: "Scheduled examinations that have not reached their opening time." },
  unscheduled: { title: "Unscheduled Examinations", description: "Published examinations waiting for the examiner to set a schedule." },
  completed: { title: "Completed Examinations", description: "Examinations you have submitted." },
  expired: { title: "Unattempted / Expired Examinations", description: "Examinations whose schedule ended without a completed submission." },
};
function categoryStatus(category: Category) {
  const statuses: Record<Category, { label: string; className: string; cardClass: string }> = {
    available: { label: "AVAILABLE NOW · START / RESUME", className: "eg-status-success", cardClass: "eg-exam-card-available" },
    upcoming: { label: "UPCOMING · NOT OPEN YET", className: "eg-status-info", cardClass: "eg-exam-card-upcoming" },
    unscheduled: { label: "UNSCHEDULED · AWAITING EXAM DATE", className: "eg-status-info", cardClass: "eg-exam-card-upcoming" },
    completed: { label: "ATTEMPTED · SUBMITTED", className: "eg-status-ai", cardClass: "eg-exam-card-completed" },
    expired: { label: "EXPIRED · NO COMPLETED ATTEMPT", className: "eg-status-danger", cardClass: "eg-exam-card-expired" },
  };
  return statuses[category];
}
function formatDate(value?: string | null) {
  return value ? formatISTDateTime(value, "—") : "Not scheduled";
}
export default function StudentDashboardSectionPage() {
  const params = useParams<{ category: string }>();
  const router = useRouter();
  const category = params.category as Category;
  const validCategory = Object.prototype.hasOwnProperty.call(sections, category);
  const [exams, setExams] = useState<Exam[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [search, setSearch] = useState("");
  const [startingExamId, setStartingExamId] = useState<number | null>(null);
  const [blockedExams, setBlockedExams] = useState<Record<number, StudentBlockDetails>>({});
  const [blockDetails, setBlockDetails] = useState<StudentBlockDetails | null>(null);

  const getHeaders = useCallback(() => {
    const token = localStorage.getItem("examguard_access_token");
    if (!token) { router.replace("/login"); return null; }
    return { Authorization: "Bearer " + token, "Content-Type": "application/json" };
  }, [router]);

  const loadExams = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const headers = getHeaders();
      if (!headers) return;
      const [profileResponse, overviewResponse] = await Promise.all([
        fetch(API_URL + "/users/me", { headers, cache: "no-store" }),
        fetch(API_URL + "/exams/student-overview", { headers, cache: "no-store" }),
      ]);
      if ([profileResponse.status, overviewResponse.status].some(status => status === 401 || status === 403)) { router.replace("/login"); return; }
      if (!profileResponse.ok) throw new Error("Unable to verify student account.");
      if (!overviewResponse.ok) {
        const data = await overviewResponse.json().catch(() => ({}));
        throw new Error(data.detail || "Unable to load your examinations.");
      }
      const profile = await profileResponse.json();
      const data = await overviewResponse.json();
      if (profile.role !== "student") { router.replace("/login"); return; }
      if (!Array.isArray(data.examinations)) throw new Error("Unexpected examination data returned by the server.");
      const categoryExams: Exam[] = data.examinations.filter((exam: Exam) => exam.category === category);
      setExams(categoryExams);
      const blockResults = await Promise.all(categoryExams.map(async (exam) => {
        try {
          const response = await fetch(API_URL + "/unblock-requests/student/" + exam.id, { headers, cache: "no-store" });
          if (!response.ok) return null;
          const block = await response.json();
          return block.blocked ? [exam.id, block as StudentBlockDetails] as const : null;
        } catch { return null; }
      }));
      setBlockedExams(Object.fromEntries(blockResults.filter((entry): entry is readonly [number, StudentBlockDetails] => entry !== null)));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Unable to load examinations.");
    } finally {
      setLoading(false);
    }
  }, [category, getHeaders, router]);

  useEffect(() => {
    if (!validCategory) { router.replace("/student/dashboard"); return; }
    loadExams();
  }, [validCategory, loadExams, router]);

  const visibleExams = useMemo(() => {
    const filtered = exams.filter(exam => (exam.title + " " + (exam.subject || "") + " " + exam.creator_name + " " + (exam.assigned_by_name || "")).toLowerCase().includes(search.toLowerCase()));
    return filtered.sort((a, b) => {
      const aTime = a.start_time ? new Date(a.start_time).getTime() : Number.MAX_SAFE_INTEGER;
      const bTime = b.start_time ? new Date(b.start_time).getTime() : Number.MAX_SAFE_INTEGER;
      return aTime - bTime || a.id - b.id;
    });
  }, [exams, search]);

  async function startExam(exam: Exam) {
    if (startingExamId !== null) return;
    if (!exam.can_start) { setError("This examination is not currently available to start."); return; }
    setError("");
    setStartingExamId(exam.id);
    try {
      const headers = getHeaders();
      if (!headers) return;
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
    } catch (err) {
      setError(err instanceof Error ? err.message : "Unable to start examination.");
    } finally {
      setStartingExamId(null);
    }
  }

  if (!validCategory) return <main className="min-h-screen bg-slate-950 p-10 text-white">Opening dashboard...</main>;
  const section = sections[category];

  return (
    <main className="eg-workspace eg-student-workspace min-h-screen text-white">
      <header className="border-b border-white/10 bg-slate-900">
        <div className="mx-auto flex max-w-7xl items-center justify-between gap-4 px-6 py-5">
          <div><Link href="/student/dashboard" className="text-2xl font-bold">ExamGuard <span className="text-blue-400">AI</span></Link><p className="mt-1 text-sm text-slate-400">Student Dashboard / {section.title}</p></div>
          <Link href="/student/dashboard" className="rounded-lg border border-white/20 px-4 py-2 text-sm hover:bg-white/10">← Dashboard</Link>
        </div>
      </header>
      {blockDetails?.blocked && <div role="alertdialog" aria-modal="true" aria-labelledby="student-blocked-title" className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/90 p-4">
        <section className="w-full max-w-lg rounded-2xl border border-red-400/40 bg-slate-900 p-6 shadow-2xl">
          <p className="text-sm font-bold uppercase tracking-wide text-red-300">Examination access blocked</p>
          <h2 id="student-blocked-title" className="mt-2 text-2xl font-bold">{blockDetails.exam_title || "Examination"}</h2>
          <p className="mt-4 text-sm leading-6 text-slate-200">You are blocked from this examination because of suspicious activity.</p>
          {blockDetails.reason && <p className="mt-3 rounded-xl bg-slate-800 p-4 text-sm text-slate-300">{blockDetails.reason}</p>}
          <div className="mt-4 rounded-xl border border-white/10 p-4 text-sm">
            <p className="font-semibold">Please contact the examiner who created this examination to request unblocking.</p>
            <p className="mt-2 text-slate-300">{blockDetails.creator?.name || "Examination creator"}</p>
            {blockDetails.creator?.email && <a className="mt-1 inline-block text-cyan-300 underline" href={"mailto:" + blockDetails.creator.email}>{blockDetails.creator.email}</a>}
          </div>
          <button type="button" onClick={() => router.push("/student/dashboard")} className="mt-5 w-full rounded-lg bg-slate-700 px-5 py-3 text-sm font-semibold hover:bg-slate-600">Return to homepage</button>
        </section>
      </div>}
      <div className="mx-auto max-w-7xl px-6 py-10">
        <div className="flex flex-wrap items-end justify-between gap-4">
          <div><h1 className="text-3xl font-bold">{section.title}</h1><p className="mt-2 text-slate-400">{section.description}</p><p className="mt-3 text-sm text-cyan-300">{exams.length} examination(s)</p></div>
          <div className="flex flex-wrap gap-3">
            <input value={search} onChange={event => setSearch(event.target.value)} placeholder="Search examinations" aria-label="Search examinations" className="rounded-lg border border-white/15 bg-slate-800 px-3 py-2 text-sm text-white" />
            <button type="button" onClick={loadExams} disabled={loading} className="rounded-lg border border-white/20 px-4 py-2 text-sm hover:bg-white/10 disabled:opacity-50">Refresh</button>
          </div>
        </div>
        {error && <div role="alert" className="mt-6 rounded-xl border border-red-500/30 bg-red-500/10 px-5 py-4 text-sm text-red-300">{error}</div>}
        {loading ? <p className="py-16 text-center text-slate-400">Loading examinations...</p> : visibleExams.length === 0 ? <section className="mt-8 rounded-2xl border border-white/10 bg-slate-900 p-10 text-center"><h2 className="text-xl font-semibold">No examinations found</h2><p className="mt-2 text-sm text-slate-400">{exams.length === 0 ? "There are no examinations in this section." : "No examinations match your search."}</p></section> :
          <section className="mt-8 grid gap-5 xl:grid-cols-2">
            {visibleExams.map(exam => <article key={exam.id} className={`eg-exam-status-card rounded-2xl border border-white/10 bg-slate-900 p-6 ${categoryStatus(category).cardClass}`}>
              <div className="flex flex-wrap items-start justify-between gap-3"><div><h2 className="text-xl font-bold">{exam.title}</h2><p className="mt-1 text-sm text-slate-400">{exam.subject || "Subject not specified"}</p></div><span className={`inline-flex min-h-9 items-center rounded-full border px-4 py-2 text-xs font-extrabold tracking-wide ${categoryStatus(category).className}`}>{blockedExams[exam.id]?.blocked ? "BLOCKED · CONTACT EXAMINER" : exam.is_in_progress ? "IN PROGRESS · RESUME" : categoryStatus(category).label}</span></div>
              <div className="mt-5 grid gap-3 text-sm sm:grid-cols-2">
                <p><span className="text-slate-500">Created by:</span> {exam.creator_name} {exam.creator_role ? "(" + exam.creator_role + ")" : ""}</p>
                <p><span className="text-slate-500">Assigned by:</span> {exam.assigned_by_name || "Unknown"} {exam.assigned_by_role ? "(" + exam.assigned_by_role + ")" : ""}</p>
                <p><span className="text-slate-500">Duration:</span> {exam.duration_minutes == null ? "Question timers only" : exam.duration_minutes + " minutes"}</p>
                <p><span className="text-slate-500">Questions:</span> {exam.total_questions}</p>
                <p><span className="text-slate-500">Maximum marks:</span> {exam.maximum_marks}</p>
                <p><span className="text-slate-500">Starts:</span> {formatDate(exam.start_time)}</p>
                <p><span className="text-slate-500">Ends:</span> {formatDate(exam.end_time)}</p>
              </div>
              {category === "completed" && <div className="mt-5 rounded-xl border border-white/10 bg-slate-800/60 p-4">{exam.result_published ? <><p className="font-semibold text-emerald-300">Result Published</p><p className="mt-2 text-sm">Obtained marks: {exam.obtained_marks ?? "—"} / {exam.result_total_marks ?? exam.maximum_marks}</p><p className="text-sm">Grade: {exam.grade || "—"}</p></> : <p className="text-sm font-semibold text-amber-300">Result Not Declared</p>}{exam.session_id && <Link href={"/student/results/" + exam.session_id} className="mt-3 inline-block text-sm font-semibold text-blue-300">View detailed performance →</Link>}</div>}
              {category === "available" ? blockedExams[exam.id]?.blocked ? <button type="button" onClick={() => setBlockDetails(blockedExams[exam.id])} className="mt-6 min-h-12 w-full rounded-lg border border-red-400/40 bg-red-500/10 px-6 py-3 text-sm font-bold text-red-200 hover:bg-red-500/20">Blocked</button> : <button type="button" onClick={() => startExam(exam)} disabled={!exam.can_start || startingExamId !== null} className="mt-6 min-h-12 w-full rounded-lg bg-cyan-600 px-6 py-3 text-sm font-bold text-white hover:bg-cyan-500 disabled:cursor-not-allowed disabled:bg-slate-700 disabled:text-slate-400">{startingExamId === exam.id ? "Opening Examination..." : exam.is_pending || exam.is_in_progress ? "Resume Examination" : exam.can_start ? "Start Examination" : "Not Started Yet"}</button> : category === "completed" ? <p className="mt-6 rounded-lg border border-white/10 px-4 py-3 text-center text-sm text-slate-400">Submitted</p> : category === "expired" ? <p className="mt-6 rounded-lg border border-white/10 px-4 py-3 text-center text-sm text-slate-400">No completed attempt</p> : <p className="mt-6 rounded-lg border border-white/10 px-4 py-3 text-center text-sm text-slate-400">Not yet available to start</p>}
            </article>)}
          </section>}
      </div>
    </main>
  );
}
