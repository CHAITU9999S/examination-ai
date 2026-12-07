"use client";
import { formatISTDateTime } from "@/lib/utils";

import { useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";

const API_URL =
  process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

interface HistoricalResult {
  result_id: number;
  session_id: number;
  exam_title: string;
  creator_name?: string | null;
  creator_role?: string | null;
  assigned_by_name?: string | null;
  assigned_by_role?: string | null;
  student_name: string;
  obtained_marks: number;
  total_marks: number;
  percentage: number;
  grade: string;
  published: boolean;
  submitted_at?: string | null;
}
interface OwnedExam {
  id: number;
  title: string;
  subject?: string | null;
  duration_minutes: number;
  total_questions: number;
  max_marks?: number | null;
  assigned_question_count?: number;
  exam_status?: string;
  created_by?: number | null;
  created_by_name?: string | null;
  created_by_role?: string | null;
  start_time?: string | null;
  end_time?: string | null;
  published_at?: string | null;
  selection_rules?: { group_counts?: Record<string, number> } | null;
}
interface ReviewSession {
  session_id: number;
  exam_id: number;
  exam_title: string;
  creator_name?: string | null;
  creator_role?: string | null;
  assigned_by_name?: string | null;
  assigned_by_role?: string | null;
  student_id: number;
  student_name: string;
  session_status: string;
  pause_report?: {
    pause_count: number;
    total_paused_seconds: number;
    is_currently_paused: boolean;
    current_pause_reason?: string | null;
    history: Array<{ reason: string; started_at: string; ended_at?: string | null; duration_seconds: number; status: string }>;
  };
  can_manage: boolean;
  submitted_at?: string | null;
  face_photo_url?: string | null;
  result_ready: boolean;
  is_published: boolean;
  obtained_marks?: number | null;
  total_marks?: number | null;
  percentage?: number | null;
}

function formatDate(value?: string | null) {
  return formatISTDateTime(value);
}

function formatPauseDuration(value?: number) {
  const seconds = Math.max(0, Math.floor(Number(value || 0)));
  if (seconds < 60) return `${seconds}s`;
  const minutes = Math.floor(seconds / 60);
  const remainingSeconds = seconds % 60;
  if (minutes < 60) return remainingSeconds ? `${minutes}m ${remainingSeconds}s` : `${minutes}m`;
  const hours = Math.floor(minutes / 60);
  const remainingMinutes = minutes % 60;
  return remainingMinutes ? `${hours}h ${remainingMinutes}m` : `${hours}h`;
}

export default function ExaminerResultsPage() {
  const router = useRouter();
  const [sessions, setSessions] = useState<ReviewSession[]>([]);
  const [ownedExams, setOwnedExams] = useState<OwnedExam[]>([]);
  const [history, setHistory] = useState<HistoricalResult[]>([]);
  const [searchTerm, setSearchTerm] = useState("");
  const [sortBy, setSortBy] = useState("latest");
  const [staffRole, setStaffRole] = useState<"admin" | "examiner">("examiner");
  const [loading, setLoading] = useState(true);
  const [publishingId, setPublishingId] = useState<number | null>(null);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [facePhotoUrls, setFacePhotoUrls] = useState<Record<number, string>>({});
  const [expandedPauseSessionId, setExpandedPauseSessionId] = useState<number | null>(null);

  const loadSessions = useCallback(async () => {
    setLoading(true);
    setError("");
    const token = localStorage.getItem("examguard_access_token");
    if (!token) {
      router.replace("/login");
      return;
    }

    try {
      const headers = { Authorization: `Bearer ${token}` };
      const [sessionsResponse, historyResponse, profileResponse, examsResponse] = await Promise.all([
        fetch(`${API_URL}/grading/sessions`, { headers, cache: "no-store" }),
        fetch(`${API_URL}/results/staff/history`, { headers, cache: "no-store" }),
        fetch(`${API_URL}/users/me`, { headers, cache: "no-store" }),
        fetch(`${API_URL}/exams`, { headers, cache: "no-store" }),
      ]);
      if ([sessionsResponse, historyResponse, profileResponse, examsResponse].some((response) => response.status === 401 || response.status === 403)) {
        router.replace("/login");
        return;
      }
      const [sessionData, historyData, profile, examsData] = await Promise.all([
        sessionsResponse.json().catch(() => ({})),
        historyResponse.json().catch(() => ({})),
        profileResponse.json().catch(() => ({})),
        examsResponse.json().catch(() => []),
      ]);
      if (!sessionsResponse.ok || !historyResponse.ok || !profileResponse.ok || !examsResponse.ok) {
        throw new Error("Unable to load examination result history.");
      }
      setStaffRole(profile.role === "admin" ? "admin" : "examiner");
      setSessions(Array.isArray(sessionData.sessions) ? sessionData.sessions : []);
      const exams = Array.isArray(examsData) ? examsData : Array.isArray(examsData?.exams) ? examsData.exams : [];
      setOwnedExams(profile.role === "admin" ? exams : exams.filter((exam: OwnedExam) => Number(exam.created_by) === Number(profile.id)));
      setHistory(Array.isArray(historyData.results) ? historyData.results : []);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Unable to load sessions.");
    } finally {
      setLoading(false);
    }
  }, [router]);

  useEffect(() => {
    loadSessions();
  }, [loadSessions]);

  useEffect(() => {
    let cancelled = false;
    const createdUrls: string[] = [];
    const token = localStorage.getItem("examguard_access_token");
    if (!token || sessions.length === 0) { setFacePhotoUrls({}); return; }
    Promise.all(sessions.filter((session) => session.face_photo_url).map(async (session) => {
      try {
        const response = await fetch(API_URL + session.face_photo_url, {
          headers: { Authorization: "Bearer " + token }, cache: "no-store",
        });
        if (!response.ok) return null;
        const blob = await response.blob();
        const url = URL.createObjectURL(blob);
        createdUrls.push(url);
        return [session.session_id, url] as const;
      } catch { return null; }
    })).then((items) => {
      if (cancelled) return;
      const next: Record<number, string> = {};
      for (const item of items) if (item) next[item[0]] = item[1];
      setFacePhotoUrls(next);
    });
    return () => { cancelled = true; createdUrls.forEach((url) => URL.revokeObjectURL(url)); };
  }, [sessions]);

  async function publishResult(sessionId: number) {
    if (!window.confirm("Publish this result so the student can view it?")) {
      return;
    }
    const token = localStorage.getItem("examguard_access_token");
    if (!token) {
      router.replace("/login");
      return;
    }

    setPublishingId(sessionId);
    setError("");
    setMessage("");
    try {
      const response = await fetch(
        `${API_URL}/grading/sessions/${sessionId}/publish`,
        {
          method: "POST",
          headers: { Authorization: `Bearer ${token}` },
        }
      );
      const data = await response.json().catch(() => ({}));
      if (!response.ok) {
        throw new Error(data.detail || "Unable to publish this result.");
      }
      setMessage(`Result for session #${sessionId} published successfully.`);
      await loadSessions();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Unable to publish result.");
    } finally {
      setPublishingId(null);
    }
  }

  const visibleSessions = useMemo(() => [...sessions]
    .filter((item) => !searchTerm.trim() || [
      item.exam_title, item.student_name, item.creator_name, item.assigned_by_name,
    ].some((value) => String(value || "").toLowerCase().includes(searchTerm.trim().toLowerCase())))
    .sort((a, b) => {
      if (sortBy === "exam") return a.exam_title.localeCompare(b.exam_title);
      if (sortBy === "student") return a.student_name.localeCompare(b.student_name);
      if (sortBy === "oldest") return String(a.submitted_at || "").localeCompare(String(b.submitted_at || ""));
      return String(b.submitted_at || "").localeCompare(String(a.submitted_at || ""));
    }), [sessions, searchTerm, sortBy]);
  const pauseHistoryRecords = useMemo(() => sessions
    .filter((session) => !searchTerm.trim() || [
      session.exam_title, session.student_name, session.creator_name, session.assigned_by_name,
    ].some((value) => String(value || "").toLowerCase().includes(searchTerm.trim().toLowerCase())))
    .flatMap((session) => (session.pause_report?.history || []).map((pause, index) => ({
      ...pause,
      session_id: session.session_id,
      exam_title: session.exam_title,
      student_name: session.student_name,
      session_status: session.session_status,
      event_key: `${session.session_id}-${pause.started_at}-${index}`,
    })))
    .sort((a, b) => new Date(b.started_at).getTime() - new Date(a.started_at).getTime()),
    [sessions, searchTerm]);
  const currentlyPausedSessions = visibleSessions.filter((session) => session.pause_report?.is_currently_paused);
  const visibleHistory = useMemo(() => [...history]
    .filter((item) => !searchTerm.trim() || [
      item.exam_title, item.student_name, item.creator_name, item.assigned_by_name,
    ].some((value) => String(value || "").toLowerCase().includes(searchTerm.trim().toLowerCase())))
    .sort((a, b) => {
      if (sortBy === "exam") return a.exam_title.localeCompare(b.exam_title);
      if (sortBy === "student") return a.student_name.localeCompare(b.student_name);
      if (sortBy === "marks") return b.obtained_marks - a.obtained_marks;
      if (sortBy === "oldest") return String(a.submitted_at || "").localeCompare(String(b.submitted_at || ""));
      return String(b.submitted_at || "").localeCompare(String(a.submitted_at || ""));
    }), [history, searchTerm, sortBy]);

  return (
    <main className="min-h-screen bg-slate-950 text-white">
      <header className="border-b border-white/10 bg-slate-900">
        <div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-4 px-6 py-5">
          <div>
            <Link href={staffRole === "admin" ? "/admin/dashboard" : "/examiner/dashboard"} className="text-2xl font-bold">
              ExamGuard <span className="text-blue-400">AI</span>
            </Link>
            <p className="mt-1 text-sm text-slate-400">{staffRole === "admin" ? "Admin / Result Publication" : "Examiner / Result Publication"}</p>
          </div>
          <Link href={staffRole === "admin" ? "/admin/dashboard" : "/examiner/dashboard"} className="rounded-lg border border-white/20 px-4 py-2 text-sm hover:bg-white/10">
            ← Dashboard
          </Link>
        </div>
      </header>

      <div className="mx-auto max-w-7xl px-6 py-10">
        <div className="flex flex-wrap items-center justify-between gap-4">
          <div>
            <h1 className="text-3xl font-bold">Result Review & Publication</h1>
            <p className="mt-2 text-slate-400">
              Review examination sessions, pause history, and result publication. Admins can review all examinations; Examiners can review examinations they created.
            </p>
          </div>
          <div className="flex flex-wrap gap-3">
            <input type="search" value={searchTerm} onChange={(event) => setSearchTerm(event.target.value)} placeholder="Search exam, student, creator, or assigner" aria-label="Search result review" className="rounded-lg border border-white/15 bg-slate-800 px-3 py-2 text-sm text-white" />
            <select value={sortBy} onChange={(event) => setSortBy(event.target.value)} aria-label="Sort result review" className="rounded-lg border border-white/15 bg-slate-800 px-3 py-2 text-sm text-white">
              <option value="latest">Latest first</option><option value="oldest">Oldest first</option><option value="exam">Examination name</option><option value="student">Student name</option><option value="marks">Highest marks</option>
            </select>
                      <button
            type="button"
            onClick={loadSessions}
            disabled={loading}
            className="rounded-lg bg-blue-600 px-5 py-2.5 text-sm font-semibold hover:bg-blue-500 disabled:opacity-50"
          >
            {loading ? "Refreshing..." : "Refresh"}
          </button>
          </div>
        </div>

        {error && <div role="alert" className="mt-6 rounded-xl border border-red-500/30 bg-red-500/10 px-5 py-4 text-sm text-red-300">{error}</div>}
        <section className="mt-8 space-y-6">
          {(() => {
            const examSessions = new Map<number, ReviewSession[]>();
            sessions.forEach((session) => {
              const current = examSessions.get(session.exam_id) || [];
              current.push(session);
              examSessions.set(session.exam_id, current);
            });
            const isSubmitted = (session: ReviewSession) => session.session_status === "submitted" || session.session_status === "auto_submitted";
            const isEvaluated = (exam: OwnedExam) => {
              if (exam.exam_status === "results_published") return true;
              const submitted = (examSessions.get(exam.id) || []).filter(isSubmitted);
              return submitted.length > 0 && submitted.every((session) => session.result_ready);
            };
            const evaluated = ownedExams.filter(isEvaluated);
            const pending = ownedExams.filter((exam) => !isEvaluated(exam) && (exam.exam_status === "completed_not_evaluated" || (examSessions.get(exam.id) || []).some(isSubmitted)));
            const renderExam = (exam: OwnedExam, evaluatedState: boolean) => (
              <article key={exam.id} className={`flex flex-col rounded-xl border p-5 ${evaluatedState ? "border-emerald-400/20 bg-emerald-500/[0.04]" : "border-amber-400/20 bg-amber-500/[0.04]"}`}>
                <div className="flex-1">
                  <h3 className="text-lg font-bold">{exam.title}</h3>
                  <p className="mt-1 text-sm text-slate-400">{exam.subject || "No subject"}</p>
                  <p className="mt-2 text-xs text-slate-400">Created by: <span className="font-medium text-slate-200">{exam.created_by_name || "You"}</span></p>
                  <dl className="mt-4 grid grid-cols-2 gap-3 text-sm">
                    <div><dt className="text-xs text-slate-500">Questions in bank</dt><dd className="mt-1">{exam.assigned_question_count ?? "—"}</dd></div>
                    <div><dt className="text-xs text-slate-500">Questions per student</dt><dd className="mt-1">{exam.total_questions}</dd></div>
                    <div><dt className="text-xs text-slate-500">Maximum time</dt><dd className="mt-1">{exam.duration_minutes} minutes</dd></div>
                    <div><dt className="text-xs text-slate-500">Maximum marks</dt><dd className="mt-1">{exam.max_marks ?? "Not available"}</dd></div>
                    <div><dt className="text-xs text-slate-500">Evaluation status</dt><dd className={evaluatedState ? "mt-1 font-semibold text-emerald-300" : "mt-1 font-semibold text-amber-300"}>{evaluatedState ? "Evaluated" : "Evaluation Pending"}</dd></div>
                    <div><dt className="text-xs text-slate-500">Scheduled start</dt><dd className="mt-1">{formatDate(exam.start_time)}</dd></div>
                    <div><dt className="text-xs text-slate-500">Scheduled end</dt><dd className="mt-1">{formatDate(exam.end_time)}</dd></div>
                    <div><dt className="text-xs text-slate-500">Published</dt><dd className="mt-1">{formatDate(exam.published_at)}</dd></div>
                    <div><dt className="text-xs text-slate-500">Exam ID</dt><dd className="mt-1">#{exam.id}</dd></div>
                  </dl>
                  <p className="mt-4 text-xs leading-5 text-slate-400">{exam.selection_rules?.group_counts ? Object.entries(exam.selection_rules.group_counts).filter(([, count]) => Number(count) > 0).map(([key, count]) => { const [difficulty, type] = key.split("|"); return `${type.replaceAll("_", " ")} / ${difficulty}: ${count}`; }).join(" · ") || "No type/difficulty breakdown configured" : "Question type and difficulty counts configured in the examination"}</p>
                </div>
                <div className="mt-5 border-t border-white/10 pt-4">
                  <Link href={`/staff/manage-exams/${exam.id}`} className="inline-flex min-h-10 items-center justify-center rounded-lg bg-cyan-600 px-5 py-2.5 text-sm font-semibold text-white transition hover:bg-cyan-500">{evaluatedState ? "View Evaluation" : "Continue Evaluation"} →</Link>
                </div>
              </article>
            );
            return <>
              <div className="rounded-2xl border border-white/10 bg-slate-900 p-6">
                <div className="flex flex-wrap items-center justify-between gap-3"><div><h2 className="text-xl font-bold">Evaluation Pending</h2><p className="mt-1 text-sm text-slate-400">Examinations you created that have submitted student attempts awaiting evaluation.</p></div><span className="text-sm text-amber-300">{pending.length} examination(s)</span></div>
                {loading ? <p className="py-8 text-center text-slate-400">Loading examinations...</p> : pending.length === 0 ? <p className="py-8 text-center text-slate-400">No examinations are currently pending evaluation.</p> : <div className="mt-5 grid gap-4 md:grid-cols-2 xl:grid-cols-3">{pending.map((exam) => renderExam(exam, false))}</div>}
              </div>
              <div className="rounded-2xl border border-white/10 bg-slate-900 p-6">
                <div className="flex flex-wrap items-center justify-between gap-3"><div><h2 className="text-xl font-bold">Evaluated Examinations</h2><p className="mt-1 text-sm text-slate-400">Examinations for which all submitted student attempts have been evaluated or results published.</p></div><span className="text-sm text-emerald-300">{evaluated.length} examination(s)</span></div>
                {loading ? <p className="py-8 text-center text-slate-400">Loading examinations...</p> : evaluated.length === 0 ? <p className="py-8 text-center text-slate-400">No evaluated examinations are available yet.</p> : <div className="mt-5 grid gap-4 md:grid-cols-2 xl:grid-cols-3">{evaluated.map((exam) => renderExam(exam, true))}</div>}
              </div>
            </>;
          })()}
        </section>
        <section aria-labelledby="pause-history-heading" className="mt-8 rounded-2xl border border-amber-400/20 bg-slate-900 p-6">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <h2 id="pause-history-heading" className="text-xl font-bold">Pause History</h2>
              <p className="mt-1 text-sm text-slate-400">Main report of student pauses and network/server interruptions across your examinations.</p>
            </div>
            <div className="flex flex-wrap gap-2 text-sm">
              <span className="rounded-full bg-slate-800 px-3 py-1.5 text-slate-200">{pauseHistoryRecords.length} pause event(s)</span>
              <span className="rounded-full bg-amber-500/10 px-3 py-1.5 text-amber-300">{currentlyPausedSessions.length} currently paused</span>
            </div>
          </div>
          {loading ? (
            <p className="py-8 text-center text-slate-400">Loading pause history...</p>
          ) : pauseHistoryRecords.length === 0 ? (
            <p className="py-8 text-center text-slate-400">No pause events are recorded for the current report filters.</p>
          ) : (
            <div className="mt-5 overflow-x-auto">
              <table className="w-full min-w-[850px] text-left text-sm">
                <thead>
                  <tr className="border-b border-white/10 text-slate-400">
                    <th className="px-3 py-3">Examination</th>
                    <th className="px-3 py-3">Student</th>
                    <th className="px-3 py-3">Pause reason</th>
                    <th className="px-3 py-3">Paused at</th>
                    <th className="px-3 py-3">Resumed at</th>
                    <th className="px-3 py-3">Duration</th>
                    <th className="px-3 py-3">Status</th>
                  </tr>
                </thead>
                <tbody>
                  {pauseHistoryRecords.map((pause) => (
                    <tr key={pause.event_key} className="border-b border-white/5 last:border-0">
                      <td className="px-3 py-3 font-medium">{pause.exam_title}<span className="mt-1 block text-xs text-slate-500">Session #{pause.session_id}</span></td>
                      <td className="px-3 py-3">{pause.student_name}</td>
                      <td className="px-3 py-3">{pause.reason === "network" ? "Network / server disconnection" : pause.reason === "suspicious_activity_block" ? "Blocked due to suspicious activity" : "Student manually paused"}</td>
                      <td className="px-3 py-3 text-slate-300">{formatDate(pause.started_at)}</td>
                      <td className="px-3 py-3 text-slate-300">{pause.ended_at ? formatDate(pause.ended_at) : "Not resumed yet"}</td>
                      <td className="px-3 py-3 tabular-nums">{formatPauseDuration(pause.duration_seconds)}</td>
                      <td className="px-3 py-3"><span className={`inline-flex rounded-full px-2.5 py-1 text-xs font-semibold ${pause.status === "active" || !pause.ended_at ? "bg-amber-500/10 text-amber-300" : "bg-emerald-500/10 text-emerald-300"}`}>{pause.ended_at ? pause.status.replaceAll("_", " ") : "Still paused"}</span></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>

        {message && <div role="status" className="mt-6 rounded-xl border border-green-500/30 bg-green-500/10 px-5 py-4 text-sm text-green-300">{message}</div>}

        <section className="mt-8 rounded-2xl border border-white/10 bg-slate-900 p-6">
          {loading ? (
            <p className="py-12 text-center text-slate-400">Loading submitted sessions...</p>
          ) : visibleSessions.length === 0 ? (
            <p className="py-12 text-center text-slate-400">No submitted sessions are available for review.</p>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full min-w-[950px] text-left text-sm">
                <thead>
                  <tr className="border-b border-white/10 text-slate-400">
                    <th className="px-4 py-3">Examination</th>
                    <th className="px-4 py-3">Student</th>
                    <th className="px-4 py-3">Candidate photo</th>
                    <th className="px-4 py-3">Progress</th>
                    <th className="px-4 py-3">Pause report</th>
                    <th className="px-4 py-3">Submitted</th>
                    <th className="px-4 py-3">Score</th>
                    <th className="px-4 py-3">Publication</th>
                    <th className="px-4 py-3">Action</th>
                  </tr>
                </thead>
                <tbody>
                  {visibleSessions.map((session) => (
                    <tr key={session.session_id} className="border-b border-white/5 last:border-0">
                      <td className="px-4 py-4 font-semibold">{session.exam_title}<span className="mt-1 block text-xs font-normal text-slate-400">Created by: {session.creator_name || "Unknown"} · Assigned by: {session.assigned_by_name || "Unknown"}</span></td>
                      <td className="px-4 py-4">{session.student_name}</td>
                      <td className="px-4 py-4">{facePhotoUrls[session.session_id] ? <img src={facePhotoUrls[session.session_id]} alt="Candidate face captured before the examination" className="h-14 w-14 rounded-lg object-cover" /> : "—"}</td>
                      <td className="px-4 py-4"><span className={`inline-flex rounded-full px-2.5 py-1 text-xs font-medium ${session.session_status === "in_progress" ? "bg-sky-500/10 text-sky-300" : session.session_status === "not_started" ? "bg-slate-500/15 text-slate-300" : session.session_status === "expired" ? "bg-rose-500/10 text-rose-300" : session.session_status === "auto_submitted" ? "bg-amber-500/10 text-amber-300" : "bg-emerald-500/10 text-emerald-300"}`}>{session.session_status === "in_progress" ? "In progress" : session.session_status === "not_started" ? "Pre-start" : session.session_status === "expired" ? "Expired" : session.session_status === "auto_submitted" ? "Auto-submitted" : "Submitted"}</span></td>
                      <td className="px-4 py-4 text-sm">
                        {session.pause_report?.is_currently_paused ? (
                          <span className="inline-flex rounded-full bg-amber-500/10 px-2.5 py-1 text-xs font-semibold text-amber-300">Paused now</span>
                        ) : session.pause_report?.pause_count ? (
                          <span className="text-slate-300">{session.pause_report.pause_count} pause(s)<span className="mt-1 block text-xs text-slate-400">{formatPauseDuration(session.pause_report.total_paused_seconds)} total</span></span>
                        ) : <span className="text-slate-500">No pauses</span>}
                        {session.pause_report?.history?.length ? (
                          <div className="mt-2">
                            <button
                              type="button"
                              onClick={() => setExpandedPauseSessionId((current) => current === session.session_id ? null : session.session_id)}
                              aria-expanded={expandedPauseSessionId === session.session_id}
                              className="text-xs font-semibold text-cyan-300 underline decoration-cyan-300/40 underline-offset-4 hover:text-cyan-200"
                            >
                              {expandedPauseSessionId === session.session_id ? "Hide history" : "View pause history"}
                            </button>
                            {expandedPauseSessionId === session.session_id && (
                              <ol className="mt-3 min-w-[260px] space-y-2">
                                {session.pause_report.history.map((pause, index) => (
                                  <li key={`${pause.started_at}-${index}`} className="rounded-lg border border-white/10 bg-slate-800/70 p-3">
                                    <p className="font-semibold text-slate-200">
                                      {pause.reason === "network" ? "Network / server disconnection" : "Student manually paused"}
                                    </p>
                                    <p className="mt-1 text-xs text-slate-400">Paused: {formatDate(pause.started_at)}</p>
                                    <p className="text-xs text-slate-400">Resumed: {pause.ended_at ? formatDate(pause.ended_at) : "Not resumed yet"}</p>
                                    <p className="mt-1 text-xs text-slate-300">Duration: {formatPauseDuration(pause.duration_seconds)} · {pause.status.replaceAll("_", " ")}</p>
                                  </li>
                                ))}
                              </ol>
                            )}
                          </div>
                        ) : null}
                      </td>
                      <td className="px-4 py-4 text-slate-400">{formatDate(session.submitted_at)}</td>
                      <td className="px-4 py-4 tabular-nums font-semibold text-cyan-300">
                        {session.result_ready
                          ? `${session.obtained_marks} / ${session.total_marks}`
                          : "Awaiting grading"}
                      </td>
                      <td className="px-4 py-4">
                        <span className={`inline-flex rounded-full px-2.5 py-1 text-xs font-medium ${session.is_published ? "bg-emerald-500/10 text-emerald-300" : "bg-amber-500/10 text-amber-300"}`}>{session.is_published ? "Published" : "Not published"}</span>
                      </td>
                      <td className="px-4 py-4">
                        {session.is_published ? (
                          <span className="text-green-300">Student can view</span>
                        ) : !session.can_manage ? (
                          <span className="text-slate-400">View only</span>
                        ) : session.session_status === "submitted" || session.session_status === "auto_submitted" ? (
                          <button
                            type="button"
                            onClick={() => publishResult(session.session_id)}
                            disabled={publishingId === session.session_id || !session.result_ready}
                            className="rounded-lg bg-blue-600 px-3 py-2 text-xs font-semibold hover:bg-blue-500 disabled:opacity-50"
                          >
                            {publishingId === session.session_id ? "Publishing..." : session.result_ready ? "Publish result" : "Awaiting grading"}
                          </button>
                        ) : (
                          <span className="text-slate-400">Awaiting submission</span>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>

        <section className="mt-8 rounded-2xl border border-white/10 bg-slate-900 p-6">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <h2 className="text-xl font-bold">Historical Results</h2>
              <p className="mt-1 text-sm text-slate-400">Previously calculated results for examinations you created.</p>
            </div>
            <span className="text-sm text-slate-400">{visibleHistory.length} of {history.length} result(s)</span>
          </div>
          {visibleHistory.length === 0 ? (
            <p className="py-8 text-center text-slate-400">No historical results are available.</p>
          ) : (
            <div className="mt-4 overflow-x-auto">
              <table className="w-full min-w-[760px] text-left text-sm">
                <thead><tr className="border-b border-white/10 text-slate-400"><th className="p-3">Examination</th><th className="p-3">Student</th><th className="p-3">Score</th><th className="p-3">Percentage</th><th className="p-3">Grade</th><th className="p-3">Status</th></tr></thead>
                <tbody>{visibleHistory.map((item) => <tr key={item.result_id} className="border-b border-white/5"><td className="p-3">{item.exam_title}<span className="mt-1 block text-xs text-slate-400">Created by: {item.creator_name || "Unknown"} · Assigned by: {item.assigned_by_name || "Unknown"}</span></td><td className="p-3">{item.student_name}</td><td className="p-3 tabular-nums font-semibold text-emerald-300">{item.obtained_marks} / {item.total_marks}</td><td className="p-3 tabular-nums font-semibold text-sky-300">{Number(item.percentage).toFixed(2)}%</td><td className="p-3"><span className="inline-flex rounded-full bg-violet-500/10 px-2.5 py-1 text-xs font-semibold text-violet-300">{item.grade || "—"}</span></td><td className="p-3"><span className={`inline-flex rounded-full px-2.5 py-1 text-xs font-medium ${item.published ? "bg-emerald-500/10 text-emerald-300" : "bg-amber-500/10 text-amber-300"}`}>{item.published ? "Published" : "Awaiting publication"}</span></td></tr>)}</tbody>
              </table>
            </div>
          )}
        </section>
      </div>
    </main>
  );
}
