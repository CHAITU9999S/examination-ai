"use client";
import type { CSSProperties } from "react";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import AdminSectionNavigation from "../../../components/AdminSectionNavigation";
import { getExactScoreStyle, getReviewTone, getReviewToneClass } from "@/lib/report-visuals";

const API_URL = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";
function getAnswerScoreStyle(awarded:number|null|undefined,maximum:number,negative:number|null|undefined):CSSProperties{
 if(awarded===null||awarded===undefined)return {backgroundColor:"#1b2938",borderColor:"#526273",color:"#edf3f7"};
 const minimum=-Math.abs(Number(negative??0));
 const range=Math.max(0.0001,Number(maximum)-minimum);
 const ratio=Math.max(0,Math.min(1,(Number(awarded)-minimum)/range));
 const start=[105,32,42],end=[20,83,45];
 const rgb=start.map((value,index)=>Math.round(value+(end[index]-value)*ratio));
 return {backgroundColor:`rgb(${rgb[0]}, ${rgb[1]}, ${rgb[2]})`,borderColor:ratio<0.5?"rgba(248,113,113,.55)":"rgba(74,222,128,.55)",color:"#f8fafc"};
}


interface ReportQuestion {
  question_id: number;
  question_order: number;
  question_text: string;
  question_type: string;
  difficulty: string;
  maximum_marks: number;
  negative_marks?: number | null;
  awarded_marks?: number | null;
  ai_suggested_marks?: number | null;
  ai_justification?: string | null;
  ai_matched_points?: string[] | null;
  ai_missed_points?: string[] | null;
  examiner_feedback?: string | null;
  rubric_scores?: Array<{criterion:string;description?:string|null;max_marks:number;awarded_marks:number}> | null;
  student_answer?: string | null;
  student_selected_options?: string[];
  correct_answer?: string | null;
  correct_options?: string[];
  options?: string[];
  question_image_url?: string | null;
  expected_answer_image_url?: string | null;
  student_answer_image_url?: string | null;
}

interface StudentReport {
  exam_id: number;
  session_id?: number | null;
  exam_title: string;
  subject?: string | null;
  student_id: number;
  session_status: string;
  pause_report?: {
    pause_count: number;
    total_paused_seconds: number;
    is_currently_paused: boolean;
    current_pause_reason?: string | null;
    history: Array<{ reason: string; started_at: string; ended_at?: string | null; duration_seconds: number; status: string }>;
  };
  paper_is_preview: boolean;
  result_published: boolean;
  result_ready?: boolean;
  mark_revision_count?: number;
  mark_revisions_remaining?: number;
  mark_revision_history?: Array<{ revision_number:number; revision_type:string; marks_snapshot:Array<{question_id:number;maximum_marks:number|null;awarded_marks:number|null}>; changed_by:number; created_at:string }>;
  obtained_marks?: number | null;
  total_marks?: number | null;
  percentage?: number | null;
  grade?: string | null;
  exam_details?: {
    duration_minutes?: number | null;
    total_questions?: number | null;
    total_marks?: number | null;
    negative_marking_enabled?: boolean | null;
    proctoring_enabled?: boolean | null;
    max_tab_switch_warnings?: number | null;
    start_time?: string | null;
    end_time?: string | null;
    creator_name?: string | null;
    assigned_by_name?: string | null;
  };
  positive_marks_earned?: number | null;
  negative_marks_deducted?: number | null;
  maximum_positive_marks?: number | null;
  configured_negative_marks?: number | null;
  evaluated_questions?: number | null;
  correct_questions?: number | null;
  wrong_questions?: number | null;
  partially_correct_questions?: number | null;
  paper: ReportQuestion[];
}

export default function AdminStudentPerformanceReportPage() {
  const params = useParams<{ examId: string; studentId: string }>();
  const router = useRouter();
  const examId = Number(params.examId);
  const studentId = Number(params.studentId);
  const [reportView, setReportView] = useState<"performance" | "paper" | "combined">("combined");
  const [report, setReport] = useState<StudentReport | null>(null);
  const [studentName, setStudentName] = useState("");
  const [viewerRole, setViewerRole] = useState<"admin" | "examiner">("admin");
  const [questionIndex, setQuestionIndex] = useState(0);
  const [questionImage, setQuestionImage] = useState("");
  const [expectedAnswerImage, setExpectedAnswerImage] = useState("");
  const [studentAnswerImage, setStudentAnswerImage] = useState("");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  const load = useCallback(async (quiet = false) => {
    if (!quiet) setLoading(true);
    setError("");
    try {
      const token = localStorage.getItem("examguard_access_token");
      if (!token) { router.replace("/login"); return; }
      const headers = { Authorization: `Bearer ${token}` };
      const profileResponse = await fetch(`${API_URL}/users/me`, { headers, cache: "no-store" });
      const profile = await profileResponse.json().catch(() => ({}));
      if (!profileResponse.ok || !["admin", "examiner"].includes(profile.role)) {
        router.replace("/login");
        return;
      }
      const performancePath = profile.role === "admin" ? "/admin/student-performance" : "/admin/performance";
      const [reportResponse, performanceResponse] = await Promise.all([
        fetch(`${API_URL}/results/exams/${examId}/students/${studentId}/paper`, { headers, cache: "no-store" }),
        fetch(`${API_URL}${performancePath}`, { headers, cache: "no-store" }),
      ]);
      const data = await reportResponse.json().catch(() => ({}));
      const performance = await performanceResponse.json().catch(() => ({}));
      if ([reportResponse, performanceResponse].some((response) => response.status === 401 || response.status === 403)) {
        router.replace("/login");
        return;
      }
      if (!reportResponse.ok || !performanceResponse.ok) {
        throw new Error(data.detail || performance.detail || "Unable to load the examination report.");
      }
      const student = (Array.isArray(performance.students) ? performance.students : []).find((item: { student_id: number; attempts?: Array<{ exam_id: number }> }) => Number(item.student_id) === studentId);
      if (!student || (profile.role === "examiner" && !(student.attempts || []).some((attempt: { exam_id: number }) => Number(attempt.exam_id) === examId))) {
        throw new Error("This student or examination is not available to your account.");
      }
      setViewerRole(profile.role);
      setStudentName(student.student_name);
      setReport(data);
      if (!quiet) setQuestionIndex(0);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Unable to load the examination report.");
    } finally { if (!quiet) setLoading(false); }
  }, [examId, router, studentId]);

  useEffect(() => {
    if (!Number.isInteger(examId) || !Number.isInteger(studentId) || examId <= 0 || studentId <= 0) {
      setError("Invalid student or examination.");
      setLoading(false);
      return;
    }
    void load();
  }, [examId, load, studentId]);

  useEffect(() => {
    const refresh = () => { if (document.visibilityState === "visible") void load(true); };
    const timer = window.setInterval(refresh, 5000);
    window.addEventListener("focus", refresh);
    return () => { window.clearInterval(timer); window.removeEventListener("focus", refresh); };
  }, [load]);

  const question = report?.paper?.[questionIndex] || null;
  const isAbsent = Boolean(report && (!report.session_id || ["expired", "not_started", "not_attempted"].includes(report.session_status)));

  useEffect(() => {
    const requestedView = new URLSearchParams(window.location.search).get("view");
    setReportView(requestedView === "paper" ? "paper" : requestedView === "performance" ? "performance" : "combined");
  }, []);

  useEffect(() => {
    let cancelled = false;
    const objectUrls: string[] = [];
    const token = localStorage.getItem("examguard_access_token");
    const loadImage = async (url?: string | null) => {
      if (!url || !token) return "";
      const response = await fetch(API_URL + url, { headers: { Authorization: `Bearer ${token}` }, cache: "no-store" });
      if (!response.ok) return "";
      const objectUrl = URL.createObjectURL(await response.blob());
      objectUrls.push(objectUrl);
      return objectUrl;
    };
    Promise.all([
      loadImage(question?.question_image_url),
      loadImage(question?.expected_answer_image_url),
      loadImage(question?.student_answer_image_url),
    ]).then(([prompt, expected, submitted]) => {
      if (!cancelled) {
        setQuestionImage(prompt);
        setExpectedAnswerImage(expected);
        setStudentAnswerImage(submitted);
      }
    }).catch(() => {
      if (!cancelled) {
        setQuestionImage("");
        setExpectedAnswerImage("");
        setStudentAnswerImage("");
      }
    });
    return () => {
      cancelled = true;
      objectUrls.forEach((url) => URL.revokeObjectURL(url));
    };
  }, [question?.question_image_url, question?.expected_answer_image_url, question?.student_answer_image_url]);

  return (
    <main className="min-h-screen bg-slate-950 text-white">
      <header className="border-b border-white/10 bg-slate-900">
        <div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-4 px-5 py-5">
          <div><Link href={viewerRole === "admin" ? "/admin/dashboard" : "/examiner/dashboard"} className="text-2xl font-bold">ExamGuard <span className="text-blue-400">AI</span></Link><p className="mt-1 text-sm text-slate-400">{viewerRole === "admin" ? "Administrator" : "Examiner"} / Student Performance Report</p></div>
          <AdminSectionNavigation previousHref={viewerRole === "admin" ? `/admin/student-examinations/${studentId}?scope=global` : `/examiner/student-tracking/${studentId}`} previousLabel={viewerRole === "admin" ? "Back to Student Examinations" : "Back to Student Tracking"} />
        </div>
      </header>
      <div className="mx-auto max-w-5xl space-y-6 px-5 py-8">
        {error && <div role="alert" className="rounded-xl border border-red-500/30 bg-red-500/10 p-4 text-red-300">{error}</div>}
        {loading ? <p className="py-12 text-center text-slate-400">Loading student report...</p> : report && (
          <>
            {reportView !== "paper" && <>
            <section className="rounded-2xl border border-white/10 bg-slate-900 p-6">
              <p className="text-sm text-cyan-300">{studentName}</p>
              <h1 className="mt-2 text-3xl font-bold">{report.exam_title}</h1>
              <p className="mt-1 text-slate-400">{report.subject || "No subject"}</p>
              <div className="mt-5 grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
                <div className="rounded-xl border border-sky-400/20 bg-sky-500/5 p-4"><p className="text-xs text-sky-200">Session status</p><p className="mt-1 font-semibold capitalize text-sky-300">{report.session_status.replaceAll("_", " ")}</p></div>
                <div className="rounded-xl border border-emerald-400/20 bg-emerald-500/5 p-4"><p className="text-xs text-emerald-200">Total marks obtained</p><p className="mt-1 font-semibold tabular-nums"><span className="rounded-md px-1.5 py-0.5" style={getExactScoreStyle(report.obtained_marks, report.total_marks ?? report.exam_details?.total_marks)}>{report.obtained_marks ?? "Not finalised"}</span></p></div>
                <div className="rounded-xl border border-cyan-400/20 bg-cyan-500/5 p-4"><p className="text-xs text-cyan-200">Maximum / total marks</p><p className="mt-1 font-semibold text-cyan-300 tabular-nums">{report.total_marks ?? report.exam_details?.total_marks ?? "Not available"}</p></div>
                <div className="rounded-xl border border-violet-400/20 bg-violet-500/5 p-4"><p className="text-xs text-violet-200">Result status</p><p className={`mt-1 font-semibold ${report.result_published ? "text-emerald-300" : "text-amber-300"}`}>{report.result_published ? "Published" : report.result_ready ? "Evaluated · awaiting publication" : "Evaluation pending"}</p></div>
                <div className="rounded-xl border border-purple-400/20 bg-purple-500/5 p-4"><p className="text-xs text-purple-200">Percentage / Grade</p><p className="mt-1 font-semibold text-purple-300 tabular-nums">{isAbsent ? "Absent" : report.result_ready ? `${report.percentage ?? "—"}% / ${report.grade || "—"}` : "Not evaluated"}</p></div>
                <div className="rounded-xl border border-green-400/20 bg-green-500/5 p-4"><p className="text-xs text-green-200">Positive marks earned</p><p className="mt-1 font-semibold text-green-300 tabular-nums">{report.positive_marks_earned ?? "Not evaluated"}</p></div>
                <div className="rounded-xl border border-rose-400/20 bg-rose-500/5 p-4"><p className="text-xs text-rose-200">Negative marks deducted</p><p className="mt-1 font-semibold text-rose-300 tabular-nums">{report.negative_marks_deducted ?? "Not evaluated"}</p></div>
                <div className="rounded-xl border border-teal-400/20 bg-teal-500/5 p-4"><p className="text-xs text-teal-200">Correct / Wrong</p><p className="mt-1 font-semibold text-teal-300 tabular-nums">{report.correct_questions ?? "—"} / {report.wrong_questions ?? "—"}</p></div>
                <div className="rounded-xl border border-amber-400/20 bg-amber-500/5 p-4"><p className="text-xs text-amber-200">Partially correct / evaluated</p><p className="mt-1 font-semibold text-amber-300 tabular-nums">{report.partially_correct_questions ?? "—"} / {report.evaluated_questions ?? "—"}</p></div>
              </div>
              <div className="mt-4 rounded-xl bg-slate-800/70 p-4 text-sm text-slate-300">
                <h2 className="font-semibold text-white">Examination details</h2>
                <div className="mt-2 grid gap-2 sm:grid-cols-2">
                  <p>Duration: {report.exam_details?.duration_minutes != null ? `${report.exam_details.duration_minutes} minutes` : "Not available"}</p>
                  <p>Questions in this paper: {report.exam_details?.total_questions ?? report.paper.length}</p>
                  <p>Positive marks available: {report.maximum_positive_marks ?? report.exam_details?.total_marks ?? "Not available"}</p>
                  <p>Configured negative marks: {report.configured_negative_marks ?? "Not available"}</p>
                  <p>Negative marking: {report.exam_details?.negative_marking_enabled == null ? "Not available" : report.exam_details.negative_marking_enabled ? "Enabled" : "Disabled"}</p>
                  <p>AI proctoring: {report.exam_details?.proctoring_enabled == null ? "Not available" : report.exam_details.proctoring_enabled ? "Enabled" : "Disabled"}</p>
                  <p>Maximum tab-switch warnings: {report.exam_details?.max_tab_switch_warnings ?? "Not available"}</p>
                  <p>Created by: {report.exam_details?.creator_name || "Not available"}</p>
                  <p>Assigned by: {report.exam_details?.assigned_by_name || "Not available"}</p>
                  <p>Starts: {report.exam_details?.start_time ? new Date(report.exam_details.start_time).toLocaleString() : "Not available"}</p>
                  <p>Ends: {report.exam_details?.end_time ? new Date(report.exam_details.end_time).toLocaleString() : "Not available"}</p>
                </div>
              </div>
            </section>
            {isAbsent && <section className="rounded-2xl border border-amber-400/30 bg-amber-500/10 p-6"><h2 className="text-xl font-bold text-amber-200">Examiner mark revision</h2><p className="mt-2 text-sm text-amber-100">Exam was expired or unattempted. No mark revision is applicable.</p></section>}
            {!isAbsent && (report.mark_revision_history || []).length > 0 && (
              <section className="rounded-2xl border border-white/10 bg-slate-900 p-6">
                <div className="flex flex-wrap items-center justify-between gap-3">
                  <h2 className="text-xl font-bold">Paper mark revision history</h2>
                  <span className="text-sm text-cyan-300">{report.mark_revision_count ?? 0}/3 revisions used</span>
                </div>
                <div className="mt-4 space-y-3">
                  {(report.mark_revision_history || []).map((revision) => (
                    <details key={revision.revision_number} className="rounded-xl border border-white/10 bg-slate-800/70 p-4">
                      <summary className="cursor-pointer font-semibold">Revision {revision.revision_number} · {revision.revision_type.replaceAll("_", " ")} · {new Date(revision.created_at).toLocaleString()}</summary>
                      <div className="mt-3 grid gap-2 text-sm text-slate-300 sm:grid-cols-2">
                        {revision.marks_snapshot.map((item) => (
                          <p key={item.question_id}>Question {item.question_id}: {item.awarded_marks ?? "—"} / {item.maximum_marks ?? "—"}</p>
                        ))}
                      </div>
                    </details>
                  ))}
                </div>
              </section>
            )}
            {report.pause_report && (
              <section className="rounded-2xl border border-white/10 bg-slate-900 p-6">
                <div className="flex flex-wrap items-center justify-between gap-3">
                  <div>
                    <h2 className="text-xl font-bold">Examination pause report</h2>
                    <p className="mt-1 text-sm text-slate-400">Manual pauses and server/network interruptions recorded for this attempt.</p>
                  </div>
                  <span className={`rounded-full px-3 py-1.5 text-xs font-semibold ${report.pause_report.is_currently_paused ? "bg-amber-500/10 text-amber-300" : "bg-slate-700 text-slate-300"}`}>
                    {report.pause_report.is_currently_paused ? "Currently paused" : `${report.pause_report.pause_count} pause(s)`}
                  </span>
                </div>
                <p className="mt-3 text-sm text-slate-300">Total paused time: {Math.floor(report.pause_report.total_paused_seconds / 60)}m {report.pause_report.total_paused_seconds % 60}s</p>
                {report.pause_report.history.length > 0 ? (
                  <ol className="mt-4 space-y-3">
                    {report.pause_report.history.map((item, index) => (
                      <li key={`${item.started_at}-${index}`} className="rounded-xl border border-white/10 bg-slate-800/70 p-4">
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <span className="font-semibold">{item.reason === "network" ? "Server / network interruption" : "Manual pause"}</span>
                          <span className={`rounded-full px-2.5 py-1 text-xs font-medium ${item.status === "paused" ? "bg-amber-500/10 text-amber-300" : "bg-emerald-500/10 text-emerald-300"}`}>{item.status.replaceAll("_", " ")}</span>
                        </div>
                        <p className={`mt-2 rounded-md border p-2 text-xs ${getReviewToneClass(getReviewTone(item.reason, item.status, item.ended_at ? "resumed" : "not resumed"))}`}>Paused: {new Date(item.started_at).toLocaleString()} · Resumed: {item.ended_at ? new Date(item.ended_at).toLocaleString() : "Not resumed"}</p>
                        <p className="mt-1 text-sm text-slate-300">Duration: {Math.floor(item.duration_seconds / 60)}m {item.duration_seconds % 60}s</p>
                      </li>
                    ))}
                  </ol>
                ) : <p className="mt-4 text-sm text-slate-400">No examination pauses were recorded.</p>}
              </section>
            )}
                        </>}
            {reportView === "paper" && (
              <section className="rounded-2xl border border-white/10 bg-slate-900 p-5">
                <p className="text-sm font-semibold text-cyan-300">{studentName}</p>
                <h1 className="mt-2 text-2xl font-bold">{report.exam_title}</h1>
                <p className="mt-1 text-sm text-slate-400">{report.subject || "No subject"}</p>
              </section>
            )}
            {reportView !== "performance" && <>
{report.paper_is_preview && <p className="rounded-xl border border-amber-400/30 bg-amber-500/10 p-4 text-sm text-amber-200">No examination session was created for this student. The questions below are a generated paper preview using the current examination selection settings; no submitted answers or marks are recorded.</p>}
            <section className="rounded-2xl border border-white/10 bg-slate-900 p-6">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div><h2 className="text-xl font-bold">Assigned Question Paper</h2><p className="mt-1 text-sm text-slate-400">Question {questionIndex + 1} of {report.paper.length}</p></div>
                <span className="rounded-lg bg-slate-800 px-3 py-2 text-sm text-cyan-300">{report.paper.length} question(s)</span>
              </div>
              {question ? (
                <article className="mt-5 rounded-xl border border-white/10 bg-slate-800/60 p-5">
                  <p className="text-xs text-cyan-300">Question {question.question_order} · {question.question_type} · {question.difficulty}</p>
                  <p className="mt-3 whitespace-pre-wrap text-base">{question.question_text}</p>
                  {questionImage && <img src={questionImage} alt="Question prompt" className="mt-4 max-h-80 rounded-lg object-contain" />}
                  {question.options?.length ? <div className="mt-4 space-y-2"><p className="text-xs font-semibold uppercase tracking-wide text-slate-400">Answer options</p>{question.options.map((option, index) => {const correct=question.correct_options?.includes(option)??false;const selected=question.student_selected_options?.includes(option)??false;const state=correct?"border-emerald-500/70 bg-emerald-900/65 text-emerald-50":selected?"border-rose-500/70 bg-rose-950/75 text-rose-50":"border-white/10 bg-slate-900 text-slate-300";const label=correct?(selected?"Correct selected":"Correct answer"):selected?"Wrong selected":"";return <div key={index} className={`flex flex-wrap items-center justify-between gap-2 rounded-lg border px-3 py-2 text-sm ${state}`}><span>{option}</span>{label&&<span className="rounded-full bg-black/20 px-2.5 py-1 text-xs font-bold">{label}</span>}</div>})}</div> : null}
                  <div className="mt-5 grid gap-4 md:grid-cols-2">
                    <div className="rounded-xl border-2 border-emerald-400/70 bg-emerald-950/70 p-4 shadow-lg shadow-emerald-950/30"><div className="flex items-center gap-2"><span className="rounded-full bg-emerald-400/20 px-2.5 py-1 text-xs font-bold uppercase tracking-wide text-emerald-200">Reference</span><p className="text-sm font-bold text-emerald-100">Expected answer</p></div><p className="mt-3 whitespace-pre-wrap text-sm leading-6 text-white">{question.correct_answer || (question.correct_options?.length ? question.correct_options.join(", ") : "No expected answer configured.")}</p>{expectedAnswerImage && <img src={expectedAnswerImage} alt="Expected answer" className="mt-3 max-h-72 rounded-lg object-contain" />}</div>
                    <div className="rounded-xl border-2 border-sky-400/70 bg-sky-950/70 p-4 shadow-lg shadow-sky-950/30" style={["short_answer","long_answer"].includes(question.question_type)&&question.student_answer?.trim()?getAnswerScoreStyle(question.awarded_marks,question.maximum_marks,question.negative_marks):undefined}><div className="flex items-center gap-2"><span className="rounded-full bg-sky-400/20 px-2.5 py-1 text-xs font-bold uppercase tracking-wide text-sky-200">Candidate</span><p className="text-sm font-bold text-sky-100">Submitted answer</p></div><p className="mt-3 whitespace-pre-wrap text-sm leading-6 text-white">{question.student_selected_options?.length ? question.student_selected_options.join(", ") : question.student_answer || "Not attempted"}</p>{studentAnswerImage && <img src={studentAnswerImage} alt="Student submitted answer" className="mt-3 max-h-72 rounded-lg object-contain" />}</div>
                  </div>
                  {(question.ai_justification || question.ai_suggested_marks != null || question.examiner_feedback) && (
                    <div className="mt-4 rounded-lg border border-violet-400/20 bg-violet-500/5 p-4">
                      <h3 className="text-sm font-semibold text-violet-200">AI analysis and Examiner evaluation</h3>
                      {question.ai_suggested_marks != null && <p className="mt-2 text-sm text-violet-100">AI suggested / assigned marks: {question.ai_suggested_marks} / {question.maximum_marks}</p>}
                      {question.ai_justification && <p className="mt-2 whitespace-pre-wrap text-sm text-slate-200">{question.ai_justification}</p>}
                      {question.ai_matched_points?.length ? <div className="mt-3"><p className="text-xs font-semibold text-emerald-300">Matched points</p><ul className="mt-1 list-disc pl-5 text-sm text-slate-300">{question.ai_matched_points.map((point,index)=><li key={index}>{point}</li>)}</ul></div> : null}
                      {question.ai_missed_points?.length ? <div className="mt-3"><p className="text-xs font-semibold text-amber-300">Missing / incorrect points</p><ul className="mt-1 list-disc pl-5 text-sm text-slate-300">{question.ai_missed_points.map((point,index)=><li key={index}>{point}</li>)}</ul></div> : null}
                      {question.examiner_feedback && <p className="mt-3 whitespace-pre-wrap text-sm text-slate-200">Examiner feedback: {question.examiner_feedback}</p>}
                    </div>
                  )}
                  <div className="mt-4 rounded-lg border border-emerald-400/20 bg-emerald-500/5 p-4"><p className="text-xs text-emerald-200">Final marks awarded / Maximum marks · Negative marks: {question.negative_marks ?? "Not available"}</p><p className="mt-1 text-xl font-bold tabular-nums"><span className="rounded-md px-1.5 py-0.5" style={getExactScoreStyle(question.awarded_marks, question.maximum_marks)}>{question.awarded_marks ?? "Not finalised"}</span> / {question.maximum_marks}</p></div>
                </article>
              ) : <p className="py-10 text-center text-slate-400">No question paper is available.</p>}
              <div className="mt-5 flex flex-wrap items-center justify-between gap-3">
                <button type="button" onClick={() => setQuestionIndex((value) => Math.max(0, value - 1))} disabled={questionIndex <= 0} className="rounded-lg border border-white/20 px-5 py-2.5 text-sm font-semibold hover:bg-white/10 disabled:opacity-40">← Previous</button>
                <span className="text-sm text-slate-400">Question {report.paper.length ? questionIndex + 1 : 0} / {report.paper.length}</span>
                <button type="button" onClick={() => setQuestionIndex((value) => Math.min(report.paper.length - 1, value + 1))} disabled={questionIndex >= report.paper.length - 1} className="rounded-lg bg-cyan-600 px-5 py-2.5 text-sm font-semibold hover:bg-cyan-500 disabled:opacity-40">Next →</button>
              </div>
            </section>
            </>}
          </>
        )}
      </div>
    </main>
  );
}
