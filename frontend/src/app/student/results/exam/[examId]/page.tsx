"use client";
import type { CSSProperties } from "react";

import { useEffect, useState } from "react";
import { getExactScoreStyle } from "@/lib/report-visuals";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import StudentReportImage from "@/components/StudentReportImage";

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


interface PaperQuestion {
  question_id: number;
  question_text: string;
  question_type: string;
  maximum_marks: number;
  negative_marks?: number | null;
  awarded_marks?: number | null;
  student_answer?: string | null;
  student_selected_options?: string[];
  correct_answer?: string | null;
  correct_options: string[];
  options: string[];
  question_image_url?: string | null;
  expected_answer_image_url?: string | null;
  student_answer_image_url?: string | null;
}
interface PaperReport {
  exam_title: string;
  subject?: string | null;
  session_status: string;
  result_published?: boolean;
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
  total_marks_obtained?: number | null;
  total_marks?: number | null;
  percentage?: number | null;
  grade?: string | null;
  evaluated_questions?: number | null;
  correct_questions?: number | null;
  wrong_questions?: number | null;
  partially_correct_questions?: number | null;
  paper: PaperQuestion[];
}

export default function StudentAssignedPaperReportPage() {
  const params = useParams<{ examId: string }>();
  const router = useRouter();
  const [report, setReport] = useState<PaperReport | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  useEffect(() => {
    let cancelled = false;
    const load = async () => {
      const token = localStorage.getItem("examguard_access_token");
      if (!token) { router.replace("/login"); return; }
      try {
        const response = await fetch(API_URL + "/results/exams/" + params.examId + "/paper", {
          headers: { Authorization: "Bearer " + token },
          cache: "no-store",
        });
        if (!response.ok) {
          const data = await response.json().catch(() => ({}));
          throw new Error(data.detail || "Unable to load the assigned question paper.");
        }
        const data = await response.json();
        if (!cancelled) setReport(data);
      } catch (err) {
        if (!cancelled) setError(err instanceof Error ? err.message : "Unable to load the question paper.");
      } finally {
        if (!cancelled) setLoading(false);
      }
    };
    if (params.examId) void load();
    return () => { cancelled = true; };
  }, [params.examId, router]);

  return (
    <main className="min-h-screen bg-slate-950 text-white">
      <header className="border-b border-white/10 bg-slate-900">
        <div className="mx-auto flex max-w-5xl flex-wrap items-center justify-between gap-4 px-6 py-5">
          <div>
            <Link href="/student/dashboard" className="text-2xl font-bold">ExamGuard <span className="text-blue-400">AI</span></Link>
            <p className="mt-1 text-sm text-slate-400">Student / Question Paper Report</p>
          </div>
          <Link href="/student/results" className="rounded-lg border border-white/20 px-4 py-2 text-sm hover:bg-white/10">← Results</Link>
        </div>
      </header>
      <div className="mx-auto max-w-5xl px-6 py-10">
        {loading ? <p className="py-12 text-center text-slate-400">Loading question paper report...</p> :
          error ? <div role="alert" className="rounded-xl border border-red-500/30 bg-red-500/10 p-5 text-red-300">{error}</div> :
          report ? <>
            <h1 className="text-3xl font-bold">{report.exam_title}</h1>
            <p className="mt-2 text-slate-400">{report.subject || "Subject not specified"} · Assigned paper · {report.session_status.replaceAll("_", " ")}</p>
            <p className="mt-4 text-sm text-slate-400">This report is available after the examination ends. It shows the question paper assigned to your account, the correct answers, and any answers you submitted.</p>
            <section className="mt-6 rounded-2xl border border-white/10 bg-slate-900 p-5">
              <h2 className="text-lg font-bold">Examination Performance Summary</h2>
              <div className="mt-4 grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
                <div className="rounded-xl border border-emerald-400/20 bg-emerald-500/5 p-4"><p className="text-xs text-emerald-200">Positive marks earned</p><p className="mt-1 text-xl font-bold text-emerald-300 tabular-nums">{report.positive_marks_earned ?? "Not evaluated"}</p></div>
                <div className="rounded-xl border border-rose-400/20 bg-rose-500/5 p-4"><p className="text-xs text-rose-200">Negative marks deducted</p><p className="mt-1 text-xl font-bold text-rose-300 tabular-nums">{report.negative_marks_deducted ?? "Not evaluated"}</p></div>
                <div className="rounded-xl border border-green-400/20 bg-green-500/5 p-4"><p className="text-xs text-green-200">Total marks obtained</p><p className="mt-1 text-xl font-bold tabular-nums"><span className="rounded-md px-1.5 py-0.5" style={getExactScoreStyle(report.total_marks_obtained, report.total_marks ?? report.exam_details?.total_marks)}>{report.total_marks_obtained ?? "Not published"}</span></p></div>
                <div className="rounded-xl border border-cyan-400/20 bg-cyan-500/5 p-4"><p className="text-xs text-cyan-200">Maximum total marks</p><p className="mt-1 text-xl font-bold text-cyan-300 tabular-nums">{report.total_marks ?? report.exam_details?.total_marks ?? "Not available"}</p></div>
                <div className="rounded-xl border border-emerald-400/20 bg-emerald-500/5 p-4"><p className="text-xs text-emerald-200">Correct questions</p><p className="mt-1 text-xl font-bold text-emerald-300 tabular-nums">{report.correct_questions ?? "Not evaluated"}</p></div>
                <div className="rounded-xl border border-rose-400/20 bg-rose-500/5 p-4"><p className="text-xs text-rose-200">Wrong questions</p><p className="mt-1 text-xl font-bold text-rose-300 tabular-nums">{report.wrong_questions ?? "Not evaluated"}</p></div>
                <div className="rounded-xl border border-amber-400/20 bg-amber-500/5 p-4"><p className="text-xs text-amber-200">Partially correct</p><p className="mt-1 text-xl font-bold text-amber-300 tabular-nums">{report.partially_correct_questions ?? "Not evaluated"}</p></div>
                <div className="rounded-xl border border-sky-400/20 bg-sky-500/5 p-4"><p className="text-xs text-sky-200">Evaluated questions</p><p className="mt-1 text-xl font-bold text-sky-300 tabular-nums">{report.evaluated_questions ?? "Not evaluated"}</p></div>
                <div className="rounded-xl border border-violet-400/20 bg-violet-500/5 p-4"><p className="text-xs text-violet-200">Percentage / Grade</p><p className="mt-1 text-xl font-bold text-violet-300 tabular-nums">{report.result_published ? `${report.percentage ?? "—"}% / ${report.grade || "—"}` : "Not published"}</p></div>
              </div>
              <div className="mt-4 grid gap-2 rounded-xl bg-slate-800/70 p-4 text-sm text-slate-300 sm:grid-cols-2">
                <p>Duration: {report.exam_details?.duration_minutes != null ? `${report.exam_details.duration_minutes} minutes` : "Not available"}</p>
                <p>Questions in this paper: {report.exam_details?.total_questions ?? report.paper.length}</p>
                <p>Positive marks available: {report.maximum_positive_marks ?? "Not available"}</p>
                <p>Configured negative marks: {report.configured_negative_marks ?? "Not available"}</p>
                <p>Negative marking: {report.exam_details?.negative_marking_enabled == null ? "Not available" : report.exam_details.negative_marking_enabled ? "Enabled" : "Disabled"}</p>
                  <p>AI proctoring: {report.exam_details?.proctoring_enabled == null ? "Not available" : report.exam_details.proctoring_enabled ? "Enabled" : "Disabled"}</p>
                  <p>Maximum tab-switch warnings: {report.exam_details?.max_tab_switch_warnings ?? "Not available"}</p>
                <p>Created by: {report.exam_details?.creator_name || "Not available"}</p>
                <p>Assigned by: {report.exam_details?.assigned_by_name || "Not available"}</p>
                <p>Starts: {report.exam_details?.start_time ? new Date(report.exam_details.start_time).toLocaleString() : "Not available"}</p>
                <p>Ends: {report.exam_details?.end_time ? new Date(report.exam_details.end_time).toLocaleString() : "Not available"}</p>
              </div>
            </section>
            <section className="mt-8 space-y-5">
              {report.paper.map((question, index) => (
                <article key={question.question_id} className="rounded-xl border border-white/10 bg-slate-900 p-5">
                  <div className="flex flex-wrap items-start justify-between gap-3">
                    <div>
                      <p className="text-xs text-slate-500">Question {index + 1} · {question.question_type.replaceAll("_", " ")}</p>
                      <h2 className="mt-2 whitespace-pre-wrap font-semibold">{question.question_text}</h2>
                      {question.question_image_url && <StudentReportImage url={question.question_image_url} alt="Question image" />}
                    </div>
                    <p className="rounded-lg border border-emerald-400/20 bg-emerald-500/5 px-3 py-2 text-sm font-semibold text-emerald-300 tabular-nums">Marks: <span className="rounded-md px-1.5 py-0.5" style={getExactScoreStyle(question.awarded_marks, question.maximum_marks)}>{question.awarded_marks ?? "—"}</span> / {question.maximum_marks} · Negative: {question.negative_marks ?? "Not available"}</p>
                  </div>
                  {question.options.length > 0 && <div className="mt-4 space-y-2">
                    <p className="text-xs font-semibold uppercase tracking-wide text-slate-400">Answer options</p>
                    {question.options.map((option, optionIndex) => {const correct=question.correct_options.includes(option);const selected=question.student_selected_options?.includes(option)??false;const state=correct?"border-emerald-500/70 bg-emerald-900/65 text-emerald-50":selected?"border-rose-500/70 bg-rose-950/75 text-rose-50":"border-white/10 bg-slate-800 text-slate-300";const label=correct?(selected?"Correct · Selected":"Correct answer"):selected?"Wrong selection":"";return <div key={optionIndex} className={`flex flex-wrap items-center justify-between gap-2 rounded-lg border px-3 py-2 text-sm ${state}`}><span>{option}</span>{label&&<span className="rounded-full bg-black/20 px-2.5 py-1 text-xs font-bold">{label}</span>}</div>})}
                  </div>}
                  <div className="mt-4 grid gap-3 sm:grid-cols-2">
                    <div className="rounded-lg border p-3" style={["short_answer","long_answer"].includes(question.question_type)&&question.student_answer?.trim()?getAnswerScoreStyle(question.awarded_marks,question.maximum_marks,question.negative_marks):undefined}>
                      <p className="text-xs font-semibold">Your answer</p>
                      <p className="mt-2 whitespace-pre-wrap text-sm text-slate-200">{question.student_selected_options?.length ? question.student_selected_options.join(", ") : question.student_answer?.trim() || (question.student_answer_image_url ? "Image answer submitted" : "Not attempted")}</p>
                      {question.student_answer_image_url && <StudentReportImage url={question.student_answer_image_url} alt="Your submitted answer image" />}
                    </div>
                    <div className="rounded-lg border border-slate-500/35 bg-slate-800/85 p-3">
                      <p className="text-xs font-semibold text-slate-300">Expected / correct answer</p>
                      {question.correct_options.length > 0 ?
                        <ul className="mt-2 list-inside list-disc space-y-1 text-sm text-slate-200">{question.correct_options.map((option, optionIndex) => <li key={optionIndex}>{option}</li>)}</ul> :
                        <p className="mt-2 whitespace-pre-wrap text-sm text-slate-200">{question.correct_answer?.trim() || "No model answer provided"}</p>}
                      {question.expected_answer_image_url && <StudentReportImage url={question.expected_answer_image_url} alt="Expected answer image" />}
                    </div>
                  </div>
                </article>
              ))}
            </section>
          </> : null}
      </div>
    </main>
  );
}
