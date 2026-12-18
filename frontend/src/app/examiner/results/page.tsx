"use client";
import { formatISTDateTime } from "@/lib/utils";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";

const API_URL =
  process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

interface HistoricalResult {
  result_id: number;
  session_id: number;
  exam_id: number;
  exam_title: string;
  creator_name?: string | null;
  creator_role?: string | null;
  assigned_by_name?: string | null;
  assigned_by_role?: string | null;
  student_name: string;
  student_id: number;
  obtained_marks: number;
  total_marks: number;
  percentage: number;
  grade: string;
  published: boolean;
  result_ready?: boolean;
  evaluation_type?: "ai" | "examiner" | "mixed" | "automatic" | "unknown" | null;
  evaluator_name?: string | null;
  mark_revision_count?: number;
  mark_revisions_remaining?: number;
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
  evaluation_type?: "ai" | "examiner" | "mixed" | "automatic" | "unknown" | null;
  evaluator_name?: string | null;
  mark_revision_count?: number;
  mark_revisions_remaining?: number;
}

function formatDate(value?: string | null) {
  return formatISTDateTime(value);
}

function evaluatorLabel(type?: string | null) {
  if (type === "ai") return "AI";
  if (type === "examiner") return "Examiner";
  if (type === "mixed") return "AI + Examiner";
  if (type === "automatic") return "Automatic scoring";
  return type === "unknown" ? "Not recorded" : "—";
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
  const [resultsSection, setResultsSection] = useState<"pending" | "completed" | "historical">("pending");
  const [resultsScope, setResultsScope] = useState<"student" | "exam">("student");
  const [selectedStudentId, setSelectedStudentId] = useState("");
  const [selectedExamId, setSelectedExamId] = useState("");
  const staticResultsContextRef = useRef<{ role: "admin" | "examiner"; userId: number; exams: OwnedExam[] } | null>(null);

  const loadSessions = useCallback(async (quiet = false) => {
    if (!quiet) setLoading(true);
    setError("");
    const token = localStorage.getItem("examguard_access_token");
    if (!token) {
      router.replace("/login");
      return;
    }

    try {
      const headers = { Authorization: `Bearer ${token}` };
      const cachedContext = staticResultsContextRef.current;
      const staticResponsesPromise = cachedContext ? Promise.resolve(null) : Promise.all([
        fetch(`${API_URL}/users/me`, { headers, cache: "no-store" }),
        fetch(`${API_URL}/exams`, { headers, cache: "no-store" }),
      ]);
      const [[sessionsResponse, historyResponse], staticResponses] = await Promise.all([
        Promise.all([
          fetch(`${API_URL}/grading/sessions`, { headers, cache: "no-store" }),
          fetch(`${API_URL}/results/staff/history`, { headers, cache: "no-store" }),
        ]),
        staticResponsesPromise,
      ]);
      if ([sessionsResponse, historyResponse, ...(staticResponses || [])].some((response) => response.status === 401 || response.status === 403)) {
        router.replace("/login");
        return;
      }
      const [sessionData, historyData] = await Promise.all([
        sessionsResponse.json().catch(() => ({})),
        historyResponse.json().catch(() => ({})),
      ]);
      if (!sessionsResponse.ok || !historyResponse.ok) {
        throw new Error("Unable to load examination result history.");
      }
      let context = cachedContext;
      if (!context) {
        if (!staticResponses) throw new Error("Unable to load examination result context.");
        const [profileResponse, examsResponse] = staticResponses;
        if (!profileResponse.ok || !examsResponse.ok) {
          throw new Error("Unable to load examination result history.");
        }
        const [profile, examsData] = await Promise.all([
          profileResponse.json().catch(() => ({})),
          examsResponse.json().catch(() => []),
        ]);
        const role = profile.role === "admin" ? "admin" : "examiner";
        const exams = Array.isArray(examsData) ? examsData : Array.isArray(examsData?.exams) ? examsData.exams : [];
        context = { role, userId: Number(profile.id), exams };
        staticResultsContextRef.current = context;
        setStaffRole(role);
      }
      const scopedExams = context.role === "admin" ? context.exams : context.exams.filter((exam: OwnedExam) => Number(exam.created_by) === context.userId);
      const scopedExamIds = new Set(scopedExams.map((exam: OwnedExam) => Number(exam.id)));
      const scopedSessions = (Array.isArray(sessionData.sessions) ? sessionData.sessions : []).filter((session: ReviewSession) => context.role === "admin" || scopedExamIds.has(Number(session.exam_id)));
      const scopedHistory = (Array.isArray(historyData.results) ? historyData.results : []).filter((item: HistoricalResult) => context.role === "admin" || scopedExamIds.has(Number(item.exam_id)));
      setSessions(scopedSessions);
      setOwnedExams(scopedExams);
      setHistory(scopedHistory);
      setSelectedStudentId((current) => current || String(scopedSessions[0]?.student_id ?? scopedHistory[0]?.student_id ?? ""));
      setSelectedExamId((current) => current || String(scopedExams[0]?.id ?? ""));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Unable to load sessions.");
    } finally {
      if (!quiet) setLoading(false);
    }
  }, [router]);

  useEffect(() => {
    loadSessions();
  }, [loadSessions]);

  useEffect(() => {
    let refreshing = false;
    const refresh = async () => {
      if (document.visibilityState !== "visible" || refreshing) return;
      refreshing = true;
      try {
        await loadSessions(true);
      } finally {
        refreshing = false;
      }
    };
    const timer = window.setInterval(() => { void refresh(); }, 15000);
    window.addEventListener("focus", refresh);
    return () => { window.clearInterval(timer); window.removeEventListener("focus", refresh); };
  }, [loadSessions]);

  const facePhotoUrlsRef = useRef<Record<number, string>>({});
  useEffect(() => {
    let cancelled = false;
    const token = localStorage.getItem("examguard_access_token");
    if (!token || sessions.length === 0) {
      setFacePhotoUrls(facePhotoUrlsRef.current);
      return;
    }
    const missingPhotos = sessions.filter(
      (session) => session.face_photo_url && !facePhotoUrlsRef.current[session.session_id]
    );
    if (missingPhotos.length === 0) {
      setFacePhotoUrls(facePhotoUrlsRef.current);
      return;
    }
    Promise.all(missingPhotos.map(async (session) => {
      try {
        const response = await fetch(API_URL + session.face_photo_url, {
          headers: { Authorization: "Bearer " + token }, cache: "no-store",
        });
        if (!response.ok) return null;
        const blob = await response.blob();
        return [session.session_id, URL.createObjectURL(blob)] as const;
      } catch { return null; }
    })).then((items) => {
      const created = items.filter((item): item is readonly [number, string] => item !== null);
      if (cancelled) {
        created.forEach(([, url]) => URL.revokeObjectURL(url));
        return;
      }
      const next = { ...facePhotoUrlsRef.current };
      for (const [sessionId, url] of created) next[sessionId] = url;
      facePhotoUrlsRef.current = next;
      setFacePhotoUrls(next);
    });
    return () => { cancelled = true; };
  }, [sessions]);

  useEffect(() => () => {
    Object.values(facePhotoUrlsRef.current).forEach((url) => URL.revokeObjectURL(url));
    facePhotoUrlsRef.current = {};
  }, []);

  async function publishResult(sessionId: number) {
    if (!window.confirm("Check the examination-wide publication conditions? All eligible student results will be released together when the conditions are satisfied.")) {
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
      setMessage(data.published ? "Results were published together to the eligible student group." : "The result is evaluated. Publication is waiting for the examination-wide completion, evaluation and timing conditions.");
      await loadSessions();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Unable to publish result.");
    } finally {
      setPublishingId(null);
    }
  }

  const studentOptions = useMemo(() => {
    const people = new Map<number, string>();
    sessions.forEach((item) => people.set(Number(item.student_id), item.student_name));
    history.forEach((item) => people.set(Number(item.student_id), item.student_name));
    return [...people.entries()].map(([id, name]) => ({ id, name })).sort((a, b) => a.name.localeCompare(b.name));
  }, [sessions, history]);
  const scopedSessions = useMemo(() => sessions.filter((item) => resultsScope === "student"
    ? selectedStudentId !== "" && Number(item.student_id) === Number(selectedStudentId)
    : selectedExamId !== "" && Number(item.exam_id) === Number(selectedExamId)), [sessions, resultsScope, selectedStudentId, selectedExamId]);
  const scopedHistory = useMemo(() => history.filter((item) => resultsScope === "student"
    ? selectedStudentId !== "" && Number(item.student_id) === Number(selectedStudentId)
    : selectedExamId !== "" && Number(item.exam_id) === Number(selectedExamId)), [history, resultsScope, selectedStudentId, selectedExamId]);
  const scopedOwnedExams = useMemo(() => {
    if (resultsScope === "exam") return ownedExams.filter((exam) => selectedExamId !== "" && Number(exam.id) === Number(selectedExamId));
    const studentExamIds = new Set([...scopedSessions.map((item) => Number(item.exam_id)), ...scopedHistory.map((item) => Number(item.exam_id))]);
    return ownedExams.filter((exam) => studentExamIds.has(Number(exam.id)));
  }, [ownedExams, resultsScope, selectedExamId, scopedSessions, scopedHistory]);
  const visibleSessions = useMemo(() => [...scopedSessions]
    .filter((item) => !searchTerm.trim() || [
      item.exam_title, item.student_name, item.creator_name, item.assigned_by_name,
    ].some((value) => String(value || "").toLowerCase().includes(searchTerm.trim().toLowerCase())))
    .sort((a, b) => {
      if (sortBy === "exam") return a.exam_title.localeCompare(b.exam_title);
      if (sortBy === "student") return a.student_name.localeCompare(b.student_name);
      if (sortBy === "oldest") return String(a.submitted_at || "").localeCompare(String(b.submitted_at || ""));
      return String(b.submitted_at || "").localeCompare(String(a.submitted_at || ""));
    }), [scopedSessions, searchTerm, sortBy]);
  const visibleHistory = useMemo(() => [...scopedHistory]
    .filter((item) => !searchTerm.trim() || [
      item.exam_title, item.student_name, item.creator_name, item.assigned_by_name,
    ].some((value) => String(value || "").toLowerCase().includes(searchTerm.trim().toLowerCase())))
    .sort((a, b) => {
      if (sortBy === "exam") return a.exam_title.localeCompare(b.exam_title);
      if (sortBy === "student") return a.student_name.localeCompare(b.student_name);
      if (sortBy === "marks") return b.obtained_marks - a.obtained_marks;
      if (sortBy === "oldest") return String(a.submitted_at || "").localeCompare(String(b.submitted_at || ""));
      return String(b.submitted_at || "").localeCompare(String(a.submitted_at || ""));
    }), [scopedHistory, searchTerm, sortBy]);
  const displayedSessions = useMemo(() => visibleSessions.filter((session) => {
    const submitted = session.session_status === "submitted" || session.session_status === "auto_submitted";
    return submitted && (resultsSection === "pending" ? !session.result_ready : session.result_ready);
  }), [visibleSessions, resultsSection]);

  const evaluationCounts = useMemo(() => {
    const examSessions = new Map<number, ReviewSession[]>();
    scopedSessions.forEach((session) => {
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
    return {
      pending: scopedOwnedExams.filter((exam) => !isEvaluated(exam) && (exam.exam_status === "completed_not_evaluated" || (examSessions.get(exam.id) || []).some(isSubmitted))).length,
      completed: scopedOwnedExams.filter(isEvaluated).length,
    };
  }, [scopedOwnedExams, scopedSessions]);

  const selectedScopeReady = resultsScope === "student" ? selectedStudentId !== "" : selectedExamId !== "";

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
              Review submitted attempts and publish results. Examiners see only examinations created by their account.
            </p>
          </div>
          <div className="flex flex-wrap gap-3">
            <input type="search" value={searchTerm} onChange={(event) => setSearchTerm(event.target.value)} placeholder="Search exam, student, creator, or assigner" aria-label="Search result review" className="rounded-lg border border-white/15 bg-slate-800 px-3 py-2 text-sm text-white" />
            <select value={sortBy} onChange={(event) => setSortBy(event.target.value)} aria-label="Sort result review" className="rounded-lg border border-white/15 bg-slate-800 px-3 py-2 text-sm text-white">
              <option value="latest">Latest first</option><option value="oldest">Oldest first</option><option value="exam">Examination name</option><option value="student">Student name</option><option value="marks">Highest marks</option>
            </select>
                      <button
            type="button"
            onClick={() => void loadSessions()}
            disabled={loading}
            className="rounded-lg bg-blue-600 px-5 py-2.5 text-sm font-semibold hover:bg-blue-500 disabled:opacity-50"
          >
            {loading ? "Refreshing..." : "Refresh"}
          </button>
          </div>
        </div>

        {error && <div role="alert" className="mt-6 rounded-xl border border-red-500/30 bg-red-500/10 px-5 py-4 text-sm text-red-300">{error}</div>}
        <div className="mt-8 flex flex-wrap gap-2 rounded-xl border border-white/10 bg-slate-900 p-2" role="tablist" aria-label="Results scope">
          <button type="button" role="tab" aria-selected={resultsScope === "student"} onClick={() => setResultsScope("student")} className={resultsScope === "student" ? "rounded-lg bg-cyan-600 px-5 py-2.5 text-sm font-semibold text-white" : "rounded-lg px-5 py-2.5 text-sm font-semibold text-slate-400 hover:bg-white/5 hover:text-white"}>Student Name Wise</button>
          <button type="button" role="tab" aria-selected={resultsScope === "exam"} onClick={() => setResultsScope("exam")} className={resultsScope === "exam" ? "rounded-lg bg-cyan-600 px-5 py-2.5 text-sm font-semibold text-white" : "rounded-lg px-5 py-2.5 text-sm font-semibold text-slate-400 hover:bg-white/5 hover:text-white"}>Examination Wise</button>
        </div>
        <section className="mt-4 rounded-xl border border-white/10 bg-slate-900/70 p-4">
          {resultsScope === "student" ? <div className="max-w-xl"><label htmlFor="result-student-select" className="mb-2 block text-sm font-semibold text-slate-200">Select Student</label><select id="result-student-select" value={selectedStudentId} onChange={(event) => setSelectedStudentId(event.target.value)} className="w-full rounded-lg border border-white/15 bg-slate-800 px-3 py-3 text-sm text-white"><option value="">Select a student</option>{studentOptions.map((student) => <option key={student.id} value={student.id}>{student.name}</option>)}</select><p className="mt-2 text-xs text-slate-400">Pending evaluations, completed evaluations, and historical results below will be limited to the selected student.</p></div>
          : <div className="max-w-xl"><label htmlFor="result-exam-select" className="mb-2 block text-sm font-semibold text-slate-200">Select Examination</label><select id="result-exam-select" value={selectedExamId} onChange={(event) => setSelectedExamId(event.target.value)} className="w-full rounded-lg border border-white/15 bg-slate-800 px-3 py-3 text-sm text-white"><option value="">Select an examination</option>{ownedExams.map((exam) => <option key={exam.id} value={exam.id}>{exam.title}</option>)}</select><p className="mt-2 text-xs text-slate-400">Choose an examination to view its pending evaluations, completed evaluations, and historical results.</p></div>}
        </section>
        <div className="mt-8 flex flex-wrap gap-2 rounded-xl border border-white/10 bg-slate-900 p-2" role="tablist" aria-label="Student or examination result views">
          <button type="button" role="tab" aria-selected={resultsSection === "pending"} onClick={() => setResultsSection("pending")} className={resultsSection === "pending" ? "rounded-lg bg-amber-500/15 px-5 py-2.5 text-sm font-semibold text-amber-200" : "rounded-lg px-5 py-2.5 text-sm font-semibold text-slate-400 hover:bg-white/5 hover:text-white"}>Evaluation Pending <span className="ml-1 text-xs">({evaluationCounts.pending})</span></button>
          <button type="button" role="tab" aria-selected={resultsSection === "completed"} onClick={() => setResultsSection("completed")} className={resultsSection === "completed" ? "rounded-lg bg-emerald-500/15 px-5 py-2.5 text-sm font-semibold text-emerald-200" : "rounded-lg px-5 py-2.5 text-sm font-semibold text-slate-400 hover:bg-white/5 hover:text-white"}>Evaluation Completed <span className="ml-1 text-xs">({evaluationCounts.completed})</span></button>
          <button type="button" role="tab" aria-selected={resultsSection === "historical"} onClick={() => setResultsSection("historical")} className={resultsSection === "historical" ? "rounded-lg bg-cyan-600 px-5 py-2.5 text-sm font-semibold text-white" : "rounded-lg px-5 py-2.5 text-sm font-semibold text-slate-400 hover:bg-white/5 hover:text-white"}>Historical Results <span className="ml-1 text-xs">({scopedHistory.length})</span></button>
        </div>
        {resultsSection !== "historical" && <>
        <section className="mt-8 space-y-6">
          {(() => {
            const examSessions = new Map<number, ReviewSession[]>();
            scopedSessions.forEach((session) => {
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
            const evaluated = scopedOwnedExams.filter(isEvaluated);
            const pending = scopedOwnedExams.filter((exam) => !isEvaluated(exam) && (exam.exam_status === "completed_not_evaluated" || (examSessions.get(exam.id) || []).some(isSubmitted)));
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
            return (
              <div className="rounded-2xl border border-white/10 bg-slate-900 p-6">
                <div className="flex flex-wrap items-center justify-between gap-4">
                  <div><h2 className="text-xl font-bold">{resultsSection === "pending" ? "Evaluation Pending" : "Evaluation Completed"}</h2><p className="mt-1 text-sm text-slate-400">Only the selected student or examination is included in this evaluation view.</p></div>
                </div>
                {!selectedScopeReady ? <p className="py-8 text-center text-slate-400">{resultsScope === "student" ? "Select a student to view their evaluation records." : "Select an examination to view its evaluation records."}</p> : loading ? <p className="py-8 text-center text-slate-400">Loading examinations...</p> :
                  (resultsSection === "pending" ? pending : evaluated).length === 0 ?
                    <p className="py-8 text-center text-slate-400">{resultsSection === "pending" ? "No examinations are currently pending evaluation." : "No completed evaluations are available yet."}</p> :
                    <div className="mt-5 grid gap-4 md:grid-cols-2 xl:grid-cols-3">{(resultsSection === "pending" ? pending : evaluated).map((exam) => renderExam(exam, resultsSection === "completed"))}</div>}
              </div>
            );
          })()}
        </section>
        {message && <div role="status" className="mt-6 rounded-xl border border-green-500/30 bg-green-500/10 px-5 py-4 text-sm text-green-300">{message}</div>}

        <section className="mt-8 rounded-2xl border border-white/10 bg-slate-900 p-6">
          {!selectedScopeReady ? (
            <p className="py-12 text-center text-slate-400">{resultsScope === "student" ? "Select a student to view their submitted examination sessions." : "Select an examination to view its submitted student sessions."}</p>
          ) : loading ? (
            <p className="py-12 text-center text-slate-400">Loading submitted sessions...</p>
          ) : displayedSessions.length === 0 ? (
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
                    <th className="px-4 py-3">Evaluated by</th>
                    <th className="px-4 py-3">Publication</th>
                    <th className="px-4 py-3">Evaluation actions</th>
                    <th className="px-4 py-3">Publication action</th>
                  </tr>
                </thead>
                <tbody>
                  {displayedSessions.map((session) => (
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
                          <Link href={`/staff/pause-history/${session.session_id}?return_to=${encodeURIComponent("/examiner/results")}`} className="mt-2 inline-flex text-xs font-semibold text-amber-200 underline underline-offset-4 hover:text-amber-100">View pause & resume history</Link>
                        ) : null}
                      </td>
                      <td className="px-4 py-4 text-slate-400">{formatDate(session.submitted_at)}</td>
                      <td className="px-4 py-4 tabular-nums font-semibold text-cyan-300">
                        {session.result_ready
                          ? `${session.obtained_marks} / ${session.total_marks}`
                          : "Awaiting grading"}
                      </td>
                      <td className="px-4 py-4">
                        {session.result_ready ? <><span className={`inline-flex rounded-full px-2.5 py-1 text-xs font-semibold ${session.evaluation_type === "ai" ? "bg-violet-500/10 text-violet-300" : session.evaluation_type === "examiner" ? "bg-sky-500/10 text-sky-300" : session.evaluation_type === "mixed" ? "bg-fuchsia-500/10 text-fuchsia-300" : "bg-slate-500/10 text-slate-300"}`}>{evaluatorLabel(session.evaluation_type)}</span><span className="mt-1 block text-xs text-slate-400">{session.evaluator_name || "Not recorded"}</span></> : <span className="text-slate-500">Pending</span>}
                      </td>
                      <td className="px-4 py-4">
                        <span className={`inline-flex rounded-full px-2.5 py-1 text-xs font-medium ${session.is_published ? "bg-emerald-500/10 text-emerald-300" : "bg-amber-500/10 text-amber-300"}`}>{session.is_published ? "Published" : "Not published"}</span>
                      </td>
                      <td className="px-4 py-4">
                        <div className="flex min-w-[190px] flex-col items-start gap-2">
                          <Link
                            href={`/staff/manage-exams/${session.exam_id}/evaluation/${session.session_id}?view=1&return_to=${encodeURIComponent("/examiner/results")}`}
                            className="inline-flex min-h-9 items-center justify-center rounded-lg border border-cyan-500/40 px-3 py-2 text-xs font-semibold text-cyan-200 transition hover:bg-cyan-500/10"
                          >
                            View Evaluation
                          </Link>
                          {session.result_ready && (() => {
                            const remaining = Number(session.mark_revisions_remaining ?? Math.max(0, 3 - Number(session.mark_revision_count || 0)));
                            return (
                              <div className="flex flex-col items-start gap-1">
                                <span className="text-[11px] text-slate-400">Re-evaluations remaining: {remaining} / 3</span>
                                {remaining > 0 ? (
                                  <Link
                                    href={`/staff/manage-exams/${session.exam_id}/evaluation/${session.session_id}?evaluate=1&return_to=${encodeURIComponent("/examiner/results")}`}
                                    className="inline-flex min-h-9 items-center justify-center rounded-lg bg-violet-600 px-3 py-2 text-xs font-semibold text-white transition hover:bg-violet-500"
                                  >
                                    Evaluate Again
                                  </Link>
                                ) : (
                                  <button
                                    type="button"
                                    disabled
                                    aria-disabled="true"
                                    className="inline-flex min-h-9 cursor-not-allowed items-center justify-center rounded-lg border border-rose-500/30 bg-rose-500/10 px-3 py-2 text-xs font-semibold text-rose-300 opacity-90"
                                  >
                                    Evaluation limit reached
                                  </button>
                                )}
                              </div>
                            );
                          })()}
                        </div>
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
                            {publishingId === session.session_id ? "Publishing..." : session.result_ready ? "Check group release" : "Awaiting grading"}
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
        </>}
        {resultsSection === "historical" && <section className="mt-8 rounded-2xl border border-white/10 bg-slate-900 p-6">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <h2 className="text-xl font-bold">Historical Results</h2>
              <p className="mt-1 text-sm text-slate-400">Previously calculated results for examinations you created.</p>
            </div>
            <span className="text-sm text-slate-400">{visibleHistory.length} of {scopedHistory.length} result(s)</span>
          </div>
          {!selectedScopeReady ? (
            <p className="py-8 text-center text-slate-400">{resultsScope === "student" ? "Select a student to view their historical results." : "Select an examination to view its historical results."}</p>
          ) : visibleHistory.length === 0 ? (
            <p className="py-8 text-center text-slate-400">No historical results are available for this selection.</p>
          ) : (
            <div className="mt-4 overflow-x-auto">
              <table className="w-full min-w-[900px] text-left text-sm">
                <thead><tr className="border-b border-white/10 text-slate-400"><th className="p-3">Examination</th><th className="p-3">Student</th><th className="p-3">Score</th><th className="p-3">Evaluated by</th><th className="p-3">Percentage</th><th className="p-3">Grade</th><th className="p-3">Status</th><th className="p-3">Evaluation actions</th></tr></thead>
                <tbody>{visibleHistory.map((item) => <tr key={item.result_id} className="border-b border-white/5"><td className="p-3">{item.exam_title}<span className="mt-1 block text-xs text-slate-400">Created by: {item.creator_name || "Unknown"} · Assigned by: {item.assigned_by_name || "Unknown"}</span></td><td className="p-3">{item.student_name}</td><td className="p-3 tabular-nums font-semibold text-emerald-300">{item.obtained_marks} / {item.total_marks}</td><td className="p-3">{item.result_ready ? <><span className={`inline-flex rounded-full px-2.5 py-1 text-xs font-semibold ${item.evaluation_type === "ai" ? "bg-violet-500/10 text-violet-300" : item.evaluation_type === "examiner" ? "bg-sky-500/10 text-sky-300" : item.evaluation_type === "mixed" ? "bg-fuchsia-500/10 text-fuchsia-300" : "bg-slate-500/10 text-slate-300"}`}>{evaluatorLabel(item.evaluation_type)}</span><span className="mt-1 block text-xs text-slate-400">{item.evaluator_name || "Not recorded"}</span></> : "—"}</td><td className="p-3 tabular-nums font-semibold text-sky-300">{Number(item.percentage).toFixed(2)}%</td><td className="p-3"><span className="inline-flex rounded-full bg-violet-500/10 px-2.5 py-1 text-xs font-semibold text-violet-300">{item.grade || "—"}</span></td><td className="p-3"><span className={`inline-flex rounded-full px-2.5 py-1 text-xs font-medium ${item.published ? "bg-emerald-500/10 text-emerald-300" : "bg-amber-500/10 text-amber-300"}`}>{item.published ? "Published" : "Awaiting publication"}</span></td><td className="p-3"><div className="flex min-w-[190px] flex-col items-start gap-2"><Link href={`/staff/manage-exams/${item.exam_id}/evaluation/${item.session_id}?view=1&return_to=${encodeURIComponent("/examiner/results")}`} className="inline-flex min-h-9 items-center justify-center rounded-lg border border-cyan-500/40 px-3 py-2 text-xs font-semibold text-cyan-200 transition hover:bg-cyan-500/10">View Evaluation</Link>{item.result_ready && (() => { const remaining=Number(item.mark_revisions_remaining ?? Math.max(0,3-Number(item.mark_revision_count||0))); return <div className="flex flex-col items-start gap-1"><span className="text-[11px] text-slate-400">Re-evaluations remaining: {remaining} / 3</span>{remaining>0 ? <Link href={`/staff/manage-exams/${item.exam_id}/evaluation/${item.session_id}?evaluate=1&return_to=${encodeURIComponent("/examiner/results")}`} className="inline-flex min-h-9 items-center justify-center rounded-lg bg-violet-600 px-3 py-2 text-xs font-semibold text-white transition hover:bg-violet-500">Evaluate Again</Link> : <button type="button" disabled aria-disabled="true" className="inline-flex min-h-9 cursor-not-allowed items-center justify-center rounded-lg border border-rose-500/30 bg-rose-500/10 px-3 py-2 text-xs font-semibold text-rose-300 opacity-90">Evaluation limit reached</button>}</div>;})()}</div></td></tr>)}</tbody>
              </table>
            </div>
          )}
        </section>}
      </div>
    </main>
  );
}
