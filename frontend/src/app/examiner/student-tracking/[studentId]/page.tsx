"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { formatISTDateTime } from "@/lib/utils";

const API_URL = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

type Attempt = {
  assignment_id: number;
  exam_id: number;
  session_id?: number | null;
  exam_title: string;
  exam_subject?: string | null;
  exam_start_time?: string | null;
  exam_end_time?: string | null;
  creator_name?: string | null;
  assigned_at?: string | null;
  started_at?: string | null;
  submitted_at?: string | null;
  session_status: string;
  status_label: string;
  is_started: boolean;
  is_taken: boolean;
  total_questions: number;
  result_published: boolean;
  marks_status: string;
};
type Student = {
  student_id: number;
  student_name: string;
  student_email: string;
  department?: string | null;
  total_assigned_examinations: number;
  total_taken_examinations: number;
  attempts: Attempt[];
};

function formatDate(value?: string | null) {
  return formatISTDateTime(value, "Not scheduled");
}

function statusStyle(status: string) {
  const normalized = status.toLowerCase();
  if (normalized.includes("completed") || normalized.includes("submitted") || normalized.includes("taken")) return "border-emerald-400/30 bg-emerald-500/10 text-emerald-200";
  if (normalized.includes("upcoming") || normalized.includes("scheduled")) return "border-sky-400/30 bg-sky-500/10 text-sky-200";
  if (normalized.includes("expired")) return "border-rose-400/30 bg-rose-500/10 text-rose-200";
  if (normalized.includes("progress") || normalized.includes("available")) return "border-cyan-400/30 bg-cyan-500/10 text-cyan-200";
  return "border-white/15 bg-slate-800 text-slate-300";
}

export default function ExaminerTrackedStudentPage() {
  const params = useParams<{ studentId: string }>();
  const router = useRouter();
  const studentId = Number(params.studentId);
  const [student, setStudent] = useState<Student | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  const loadStudent = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const token = localStorage.getItem("examguard_access_token");
      if (!token) { router.replace("/login"); return; }
      const headers = { Authorization: `Bearer ${token}` };
      const [profileResponse, performanceResponse] = await Promise.all([
        fetch(`${API_URL}/users/me`, { headers, cache: "no-store" }),
        fetch(`${API_URL}/admin/performance`, { headers, cache: "no-store" }),
      ]);
      const profile = await profileResponse.json().catch(() => ({}));
      const data = await performanceResponse.json().catch(() => ({}));
      if (profileResponse.status === 401 || performanceResponse.status === 401 || profileResponse.status === 403 || performanceResponse.status === 403) {
        router.replace("/login");
        return;
      }
      if (!profileResponse.ok || !performanceResponse.ok) throw new Error(data.detail || "Unable to load this student's assigned examinations.");
      if (profile.role !== "examiner") { router.replace("/login"); return; }
      const found = (Array.isArray(data.students) ? data.students : []).find((item: Student) => Number(item.student_id) === studentId);
      if (!found) throw new Error("This student has no examinations assigned by your examiner account.");
      setStudent(found);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Unable to load assigned examinations.");
    } finally {
      setLoading(false);
    }
  }, [router, studentId]);

  useEffect(() => { void loadStudent(); }, [loadStudent]);

  return (
    <main className="eg-workspace eg-examiner-workspace min-h-screen bg-slate-950 text-white">
      <header className="eg-workspace-header">
        <div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-4 px-6 py-5">
          <div>
            <Link href="/examiner/dashboard" className="text-2xl font-bold">ExamGuard <span className="text-teal-300">AI</span></Link>
            <p className="mt-1 text-sm text-slate-400">Examiner / Student Tracking</p>
          </div>
          <Link href="/examiner/student-tracking" className="rounded-lg border border-white/15 px-4 py-2 text-sm transition hover:bg-white/5">Back to Students</Link>
        </div>
      </header>
      <div className="mx-auto max-w-7xl px-6 py-10">
        <section className="eg-workspace-hero mb-7">
          <p className="eg-role-kicker">ASSIGNED EXAMINATIONS</p>
          <h1 className="eg-workspace-title">{student?.student_name || "Student Examinations"}</h1>
          {student && <p className="eg-workspace-subtitle">{student.student_email} · {student.department || "Department not set"} · Student ID {student.student_id}</p>}
        </section>
        {error && <div role="alert" className="mb-5 rounded-xl border border-red-500/30 bg-red-500/10 p-4 text-sm text-red-300">{error}</div>}
        {loading ? <p className="py-12 text-center text-slate-400">Loading assigned examinations...</p> : student ? <>
          <section className="mb-6 grid gap-4 sm:grid-cols-2">
            <article className="eg-stat-card p-5"><p className="text-sm text-slate-400">Assigned examinations</p><p className="mt-2 text-3xl font-bold tabular-nums text-cyan-300">{student.total_assigned_examinations}</p></article>
            <article className="eg-stat-card p-5"><p className="text-sm text-slate-400">Examinations taken</p><p className="mt-2 text-3xl font-bold tabular-nums text-emerald-300">{student.total_taken_examinations}</p></article>
          </section>
          <section className="rounded-2xl border border-white/10 bg-slate-900 p-5">
            <div className="mb-5 flex flex-wrap items-center justify-between gap-3">
              <div><h2 className="text-xl font-bold">Examinations assigned to this student</h2><p className="mt-1 text-sm text-slate-400">Only examinations assigned by your examiner account are listed here.</p></div>
              <button type="button" onClick={() => void loadStudent()} className="rounded-lg border border-white/15 px-4 py-2 text-sm transition hover:bg-white/5">Refresh</button>
            </div>
            {student.attempts.length === 0 ? <p className="py-10 text-center text-slate-400">No examinations have been assigned to this student by your account.</p> : <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
              {student.attempts.map((attempt) => <article key={attempt.assignment_id} className="flex flex-col rounded-xl border border-white/10 bg-slate-950/70 p-5">
                <div className="flex-1">
                  <h3 className="text-lg font-semibold">{attempt.exam_title}</h3>
                  <p className="mt-1 text-sm text-cyan-200">{attempt.exam_subject || "No subject"}</p>
                  <p className="mt-3 text-xs text-slate-400">Created by: {attempt.creator_name || "You"}</p>
                  <div className="mt-4 space-y-2 text-sm"><p><span className="text-slate-500">Scheduled start:</span> {formatDate(attempt.exam_start_time)}</p><p><span className="text-slate-500">Scheduled end:</span> {formatDate(attempt.exam_end_time)}</p><p><span className="text-slate-500">Assigned:</span> {formatDate(attempt.assigned_at)}</p></div>
                  <span className={`mt-4 inline-flex rounded-full border px-3 py-1 text-xs font-semibold ${statusStyle(attempt.status_label)}`}>{attempt.status_label}</span>
                  <p className="mt-3 text-xs text-slate-400">Evaluation: {attempt.marks_status || "Not evaluated"} · Result: {attempt.result_published ? "Published" : "Not published"}</p>
                </div>
                {attempt.session_id ? <Link href={`/staff/manage-exams/${attempt.exam_id}/evaluation/${attempt.session_id}?return_to=%2Fexaminer%2Fstudent-tracking%2F${studentId}`} className="mt-5 inline-flex min-h-10 items-center justify-center rounded-lg bg-cyan-600 px-4 py-2.5 text-sm font-semibold text-white transition hover:bg-cyan-500">View This Student’s Report & Review →</Link> : <p className="mt-5 rounded-lg border border-white/10 bg-slate-900 px-4 py-3 text-center text-xs text-slate-400">No examination session has been started by this student yet.</p>}
              </article>)}
            </div>}
          </section>
        </> : null}
      </div>
    </main>
  );
}
