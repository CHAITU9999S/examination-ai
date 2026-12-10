"use client";
import type { CSSProperties } from "react";

import { useCallback, useEffect, useState } from "react";
import { getExactScoreStyle, getReviewTone, getReviewToneClass } from "@/lib/report-visuals";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import StudentReportImage from "@/components/StudentReportImage";

const API_URL =
  process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";
function getAnswerScoreStyle(awarded:number|null|undefined,maximum:number,negative:number|null|undefined):CSSProperties{
 if(awarded===null||awarded===undefined)return {backgroundColor:"#1b2938",borderColor:"#526273",color:"#edf3f7"};
 const minimum=-Math.abs(Number(negative??0));
 const range=Math.max(0.0001,Number(maximum)-minimum);
 const ratio=Math.max(0,Math.min(1,(Number(awarded)-minimum)/range));
 const start=[105,32,42],end=[20,83,45];
 const rgb=start.map((value,index)=>Math.round(value+(end[index]-value)*ratio));
 return {backgroundColor:`rgb(${rgb[0]}, ${rgb[1]}, ${rgb[2]})`,borderColor:ratio<0.5?"rgba(248,113,113,.55)":"rgba(74,222,128,.55)",color:"#f8fafc"};
}


interface QuestionResult {
  question_id: number;
  question_text?: string | null;
  question_type?: string;
  student_answer?: string | null;
  student_selected_options?: string[];
  options?: string[];
  correct_answer?: string | null;
  correct_options?: string[];
  question_image_url?: string | null;
  expected_answer_image_url?: string | null;
  student_answer_image_url?: string | null;
  maximum_marks: number;
  negative_marks?: number | null;
  awarded_marks: number;
  outcome: "correct" | "incorrect" | "partial" | "unanswered";
  examiner_feedback?: string | null;
  rubric_scores?: Array<{
    criterion: string;
    description?: string | null;
    max_marks: number;
    awarded_marks: number;
  }> | null;
  image_annotations?: Array<{
    annotation_type: string;
    x: number;
    y: number;
    width: number;
    height: number;
    text: string;
  }> | null;
}

interface CohortDistribution {
  cohort_size: number;
  current_student_percentage: number | null;
  score_bands: Array<{
    label: string;
    count: number;
    share_percentage: number;
  }>;
}

interface ResultDetails {
  exam_title: string;
  subject?: string | null;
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
  };
  positive_marks_earned?: number | null;
  negative_marks_deducted?: number | null;
  maximum_positive_marks?: number | null;
  configured_negative_marks?: number | null;
  evaluated_questions?: number | null;
  correct_questions?: number | null;
  wrong_questions?: number | null;
  partially_correct_questions?: number | null;
  unanswered_questions?: number | null;
  creator_name?: string | null;
  creator_role?: string | null;
  assigned_by_name?: string | null;
  assigned_by_role?: string | null;
  total_marks: number;
  obtained_marks: number;
  percentage: number;
  grade: string;
  percentile: number;
  cohort_distribution?: CohortDistribution;
  published_at?: string | null;
  last_updated_at?: string | null;
  face_photo_url?: string | null;
  question_results: QuestionResult[];
}

interface ResultStatus {
  exam_title: string;
  subject?: string | null;
  creator_name?: string | null;
  creator_role?: string | null;
  assigned_by_name?: string | null;
  assigned_by_role?: string | null;
  session_status: string | null;
  submitted_at?: string | null;
  result_published: boolean;
}

export default function StudentResultDetailPage() {
  const router = useRouter();
  const params = useParams<{ sessionId: string }>();
  const sessionId = params.sessionId;

  const [result, setResult] = useState<ResultDetails | null>(null);
  const [notDeclared, setNotDeclared] = useState<ResultStatus | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [facePhotoUrl, setFacePhotoUrl] = useState("");
  const [questionIndex, setQuestionIndex] = useState(0);

  const loadResult = useCallback(async (quiet = false) => {
    if (!quiet) setLoading(true);
    setError("");
    const token = localStorage.getItem("examguard_access_token");
    if (!token) {
      router.replace("/login");
      return;
    }

    try {
      const statusResponse = await fetch(`${API_URL}/results/session-status/${sessionId}`, {
        headers: { Authorization: `Bearer ${token}` },
        cache: "no-store",
      });
      if (statusResponse.status === 401 || statusResponse.status === 403) {
        router.replace("/login");
        return;
      }
      if (!statusResponse.ok) {
        const data = await statusResponse.json().catch(() => ({}));
        throw new Error(data.detail || "Unable to load examination status.");
      }
      const statusData: ResultStatus = await statusResponse.json();
      if (!statusData.result_published) {
        setNotDeclared(statusData);
        setResult(null);
        return;
      }
      setNotDeclared(null);
      const response = await fetch(`${API_URL}/results/${sessionId}`, {
        headers: { Authorization: `Bearer ${token}` },
        cache: "no-store",
      });
      if (!response.ok) {
        const data = await response.json().catch(() => ({}));
        throw new Error(data.detail || "Unable to load result details.");
      }
      setResult(await response.json());
      if (!quiet) setQuestionIndex(0);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Unable to load result.");
    } finally {
      if (!quiet) setLoading(false);
    }
  }, [router, sessionId]);

  useEffect(() => {
    if (sessionId) loadResult();
  }, [loadResult, sessionId]);

  useEffect(() => {
    const refresh = () => { if (document.visibilityState === "visible") void loadResult(true); };
    const timer = window.setInterval(refresh, 5000);
    window.addEventListener("focus", refresh);
    return () => { window.clearInterval(timer); window.removeEventListener("focus", refresh); };
  }, [loadResult]);

  useEffect(() => {
    if (!result?.face_photo_url) { setFacePhotoUrl(""); return; }
    let cancelled = false;
    let objectUrl: string | null = null;
    const token = localStorage.getItem("examguard_access_token");
    if (!token) return;
    fetch(API_URL + result.face_photo_url, { headers: { Authorization: "Bearer " + token }, cache: "no-store" })
      .then(async (response) => {
        if (!response.ok) throw new Error("Unable to load the examination face photo.");
        return response.blob();
      })
      .then((blob) => {
        objectUrl = URL.createObjectURL(blob);
        if (!cancelled) setFacePhotoUrl(objectUrl);
        else URL.revokeObjectURL(objectUrl);
      })
      .catch(() => { if (!cancelled) setFacePhotoUrl(""); });
    return () => { cancelled = true; if (objectUrl) URL.revokeObjectURL(objectUrl); };
  }, [result?.face_photo_url]);

  const percentage = Math.max(0, Math.min(100, Number(result?.percentage || 0)));
  const currentQuestion = result?.question_results[questionIndex] || null;
  const questionCount = result?.question_results.length || 0;

  return (
    <main className="min-h-screen bg-slate-950 text-white">
      <header className="border-b border-white/10 bg-slate-900">
        <div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-4 px-6 py-5">
          <div>
            <Link href="/student/results" className="text-2xl font-bold">
              ExamGuard <span className="text-blue-400">AI</span>
            </Link>
            <p className="mt-1 text-sm text-slate-400">Examination Performance</p>
          </div>
          <Link href="/student/results" className="rounded-lg border border-white/20 px-4 py-2 text-sm hover:bg-white/10">
            ← My Results
          </Link>
        </div>
      </header>

      <div className="mx-auto max-w-5xl px-6 py-10">
        {loading ? (
          <p className="py-16 text-center text-slate-400">Loading result...</p>
        ) : error ? (
          <div role="alert" className="rounded-xl border border-red-500/30 bg-red-500/10 px-5 py-4 text-red-300">
            {error}
          </div>
        ) : notDeclared ? (
          <section className="rounded-2xl border border-amber-500/20 bg-slate-900 p-8">
            <h1 className="text-2xl font-bold">{notDeclared.exam_title}</h1>
            <p className="mt-2 text-sm text-slate-400">{notDeclared.subject || "Examination performance"}</p>
            <p className="mt-2 text-xs text-slate-400">Created by: {notDeclared.creator_name || "Unknown"} · Assigned by: {notDeclared.assigned_by_name || "Unknown"}</p>
            <div className="mt-6 rounded-xl border border-amber-500/20 bg-amber-500/5 p-5">
              <p className="font-semibold text-amber-300">Result Not Declared</p>
              <p className="mt-2 text-sm text-slate-300">Your examination has been submitted or expired, but the result has not yet been published. Marks and question-wise evaluation will appear here after publication.</p>
              <p className="mt-3 text-xs capitalize text-slate-400">Session status: {(notDeclared.session_status || "not available").replaceAll("_", " ")}</p>
            </div>
          </section>
        ) : result ? (
          <>
            <h1 className="text-3xl font-bold">{result.exam_title}</h1>
            <p className="mt-2 text-xs text-slate-400">Created by: {result.creator_name || "Unknown"} · Assigned by: {result.assigned_by_name || "Unknown"}</p>
            <p className="mt-1 text-xs text-slate-500">Latest result update: {result.last_updated_at ? new Date(result.last_updated_at).toLocaleString() : "Not available"}</p>
            <section className="mt-6 rounded-2xl border border-white/10 bg-slate-900 p-5">
              <h2 className="text-lg font-bold">Examination Performance Summary</h2>
              <div className="mt-4 grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
                <article className="rounded-xl border border-emerald-400/20 bg-emerald-500/5 p-4"><p className="text-xs text-emerald-200">Positive marks earned</p><p className="mt-1 text-xl font-bold text-emerald-300 tabular-nums">{result.positive_marks_earned ?? "Not available"}</p></article>
                <article className="rounded-xl border border-rose-400/20 bg-rose-500/5 p-4"><p className="text-xs text-rose-200">Negative marks deducted</p><p className="mt-1 text-xl font-bold text-rose-300 tabular-nums">{result.negative_marks_deducted ?? "Not available"}</p></article>
                <article className="rounded-xl border border-green-400/20 bg-green-500/5 p-4"><p className="text-xs text-green-200">Total marks obtained</p><p className="mt-1 text-xl font-bold tabular-nums"><span className="rounded-md px-1.5 py-0.5" style={getExactScoreStyle(result.obtained_marks, result.total_marks)}>{result.obtained_marks}</span></p></article>
                <article className="rounded-xl border border-cyan-400/20 bg-cyan-500/5 p-4"><p className="text-xs text-cyan-200">Maximum total marks</p><p className="mt-1 text-xl font-bold text-cyan-300 tabular-nums">{result.total_marks}</p></article>
                <article className="rounded-xl border border-emerald-400/20 bg-emerald-500/5 p-4"><p className="text-xs text-emerald-200">Correct questions</p><p className="mt-1 text-xl font-bold text-emerald-300 tabular-nums">{result.correct_questions ?? "Not available"}</p></article>
                <article className="rounded-xl border border-rose-400/20 bg-rose-500/5 p-4"><p className="text-xs text-rose-200">Wrong questions</p><p className="mt-1 text-xl font-bold text-rose-300 tabular-nums">{result.wrong_questions ?? "Not available"}</p></article>
                <article className="rounded-xl border border-amber-400/20 bg-amber-500/5 p-4"><p className="text-xs text-amber-200">Partially correct</p><p className="mt-1 text-xl font-bold text-amber-300 tabular-nums">{result.partially_correct_questions ?? "Not available"}</p></article>
                <article className="rounded-xl border border-sky-400/20 bg-sky-500/5 p-4"><p className="text-xs text-sky-200">Unanswered / evaluated</p><p className="mt-1 text-xl font-bold text-sky-300 tabular-nums">{result.unanswered_questions ?? "—"} / {result.evaluated_questions ?? "—"}</p></article>
              </div>
              <div className="mt-4 grid gap-2 rounded-xl bg-slate-800/70 p-4 text-sm text-slate-300 sm:grid-cols-2">
                <p>Subject: {result.subject || "Not available"}</p>
                <p>Duration: {result.exam_details?.duration_minutes != null ? `${result.exam_details.duration_minutes} minutes` : "Not available"}</p>
                <p>Questions in paper: {result.exam_details?.total_questions ?? result.question_results.length}</p>
                <p>Positive marks available: {result.maximum_positive_marks ?? "Not available"}</p>
                <p>Configured negative marks: {result.configured_negative_marks ?? "Not available"}</p>
                <p>Negative marking: {result.exam_details?.negative_marking_enabled == null ? "Not available" : result.exam_details.negative_marking_enabled ? "Enabled" : "Disabled"}</p>
                  <p>AI proctoring: {result.exam_details?.proctoring_enabled == null ? "Not available" : result.exam_details.proctoring_enabled ? "Enabled" : "Disabled"}</p>
                  <p>Maximum tab-switch warnings: {result.exam_details?.max_tab_switch_warnings ?? "Not available"}</p>
                <p>Starts: {result.exam_details?.start_time ? new Date(result.exam_details.start_time).toLocaleString() : "Not available"}</p>
                <p>Ends: {result.exam_details?.end_time ? new Date(result.exam_details.end_time).toLocaleString() : "Not available"}</p>
              </div>
            </section>
            {result.face_photo_url && (
              <section className="mt-6 flex justify-end">
                <figure className="w-32 rounded-xl border border-white/10 bg-slate-900 p-3 text-center">
                  {facePhotoUrl ? <img src={facePhotoUrl} alt="Your face photo captured before the examination" className="h-28 w-full rounded-lg object-cover" /> : <div className="flex h-28 items-center justify-center text-xs text-slate-400">Loading photo...</div>}
                  <figcaption className="mt-2 text-xs text-slate-400">Your examination photo</figcaption>
                </figure>
              </section>
            )}
            <section className="mt-8 grid gap-5 sm:grid-cols-2 lg:grid-cols-4">
              <article className="rounded-2xl border border-emerald-400/20 bg-emerald-500/[0.05] p-6">
                <p className="text-sm text-emerald-200">Overall score</p>
                <p className="mt-3 text-3xl font-bold tabular-nums text-emerald-300">
                  <span style={getExactScoreStyle(result.obtained_marks, result.total_marks)} className="rounded-md px-1.5 py-0.5">{result.obtained_marks}</span> / {result.total_marks}
                </p>
              </article>
              <article className="rounded-2xl border border-sky-400/20 bg-sky-500/[0.05] p-6">
                <p className="text-sm text-sky-200">Percentage</p>
                <p className="mt-3 text-3xl font-bold tabular-nums text-sky-300">{percentage.toFixed(2)}%</p>
                <div className="mt-4 h-2 overflow-hidden rounded-full bg-slate-700">
                  <div className="h-full rounded-full bg-sky-400" style={{ width: `${percentage}%` }} />
                </div>
              </article>
              <article className="rounded-2xl border border-violet-400/20 bg-violet-500/[0.05] p-6">
                <p className="text-sm text-violet-200">Grade</p>
                <p className="mt-3 text-3xl font-bold text-cyan-300">{result.grade || "—"}</p>
              </article>
              <article className="rounded-2xl border border-purple-400/20 bg-purple-500/[0.05] p-6">
                <p className="text-sm text-purple-200">Cohort percentile</p>
                <p className="mt-3 text-3xl font-bold tabular-nums text-purple-300">{Number(result.percentile).toFixed(1)}</p>
                <div className="mt-4 h-2 overflow-hidden rounded-full bg-slate-700" aria-label="Cohort percentile">
                  <div
                    className="h-full rounded-full bg-purple-500"
                    style={{ width: `${Math.max(0, Math.min(100, Number(result.percentile || 0)))}%` }}
                  />
                </div>
                <p className="mt-2 text-xs text-slate-500">Compared with published results for this exam.</p>
              </article>
            </section>

            {result.cohort_distribution && (
              <section className="mt-8 rounded-2xl border border-white/10 bg-slate-900 p-6">
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div>
                    <h2 className="text-xl font-bold">Cohort score distribution</h2>
                    <p className="mt-1 text-sm text-slate-400">
                      Anonymized published scores for this examination
                    </p>
                  </div>
                  <p className="text-sm text-slate-400">
                    {result.cohort_distribution.cohort_size} published results
                  </p>
                </div>
                <div
                  className="mt-6 grid grid-cols-5 items-end gap-2 sm:grid-cols-10"
                  role="img"
                  aria-label="Distribution of published student scores grouped into ten-percent bands"
                >
                  {result.cohort_distribution.score_bands.map((band) => {
                    const maxShare = Math.max(
                      1,
                      ...result.cohort_distribution!.score_bands.map((item) => item.share_percentage)
                    );
                    const currentPercentage =
                      result.cohort_distribution!.current_student_percentage;
                    const bandStart = Number(band.label.split("-")[0]);
                    const isCurrentBand =
                      currentPercentage !== null &&
                      Math.min(9, Math.floor(currentPercentage / 10)) ===
                        Math.floor(bandStart / 10);
                    return (
                      <div key={band.label} className="flex min-w-0 flex-col items-center gap-2">
                        <span className="text-[10px] tabular-nums text-slate-400">{band.count}</span>
                        <div className="flex h-32 w-full items-end rounded-t bg-slate-800">
                          <div
                            className={`w-full rounded-t ${isCurrentBand ? "bg-purple-400" : "bg-blue-500"}`}
                            style={{ height: `${Math.max(3, (band.share_percentage / maxShare) * 100)}%` }}
                            title={`${band.label}: ${band.count} students`}
                          />
                        </div>
                        <span className="text-[9px] text-slate-400 sm:text-[10px]">{band.label}</span>
                      </div>
                    );
                  })}
                </div>
                <p className="mt-4 text-xs text-slate-500">
                  Purple marks the score band containing your result. Individual student scores are not disclosed.
                </p>
              </section>
            )}

            <section className="mt-10 rounded-2xl border border-white/10 bg-slate-900 p-5">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div>
                  <h2 className="text-xl font-bold">Question-wise evaluation</h2>
                  <p className="mt-1 text-sm text-slate-400">Question {questionCount ? questionIndex + 1 : 0} of {questionCount}</p>
                </div>
                {currentQuestion && <span className={`rounded-full px-3 py-1 text-xs font-semibold capitalize ${currentQuestion.outcome === "correct" ? "bg-emerald-500/10 text-emerald-300" : currentQuestion.outcome === "incorrect" ? "bg-rose-500/10 text-rose-300" : currentQuestion.outcome === "partial" ? "bg-amber-500/10 text-amber-300" : "bg-slate-700 text-slate-300"}`}>{currentQuestion.outcome}</span>}
              </div>
              {currentQuestion ? (
                <article className="mt-5">
                  <div className="flex flex-wrap items-start justify-between gap-3">
                    <div className="min-w-0 flex-1">
                      <p className="text-xs text-slate-500">{currentQuestion.question_type || "Question"} · Question {questionIndex + 1}</p>
                      <p className="mt-2 whitespace-pre-wrap font-medium">{currentQuestion.question_text || "Question text unavailable"}</p>
                      {currentQuestion.question_image_url && <StudentReportImage url={currentQuestion.question_image_url} alt="Question image" />}
                    </div>
                    <div className="rounded-xl border border-emerald-400/20 bg-emerald-500/5 px-4 py-3">
                      <p className="text-xs text-slate-400">Final marks awarded · Negative marks: {currentQuestion.negative_marks ?? "Not available"}</p>
                      <p className="mt-1 text-xl font-bold tabular-nums"><span className="rounded-md px-1.5 py-0.5" style={getExactScoreStyle(currentQuestion.awarded_marks, currentQuestion.maximum_marks)}>{currentQuestion.awarded_marks}</span> / {currentQuestion.maximum_marks}</p>
                    </div>
                  </div>
                  {currentQuestion.options?.length ? (
                    <div className="mt-5 space-y-2">
                      <p className="text-xs font-semibold uppercase tracking-wide text-slate-400">Answer options</p>
                      {currentQuestion.options.map((option,index)=>{const correct=currentQuestion.correct_options?.includes(option)??false;const selected=currentQuestion.student_selected_options?.includes(option)??false;const state=correct?"border-emerald-500/70 bg-emerald-900/65 text-emerald-50":selected?"border-rose-500/70 bg-rose-950/75 text-rose-50":"border-white/10 bg-slate-800 text-slate-300";const label=correct?(selected?"Correct selected":"Correct answer"):selected?"Wrong selected":"";return <div key={index} className={`flex flex-wrap items-center justify-between gap-2 rounded-lg border px-3 py-2 text-sm ${state}`}><span>{option}</span>{label&&<span className="rounded-full bg-black/20 px-2.5 py-1 text-xs font-bold">{label}</span>}</div>})}
                    </div>
                  ) : null}
                  <div className="mt-5 grid gap-3 sm:grid-cols-2">
                    <div className="rounded-lg border p-4" style={["short_answer","long_answer"].includes(currentQuestion.question_type||"")&&currentQuestion.student_answer?.trim()?getAnswerScoreStyle(currentQuestion.awarded_marks,currentQuestion.maximum_marks,currentQuestion.negative_marks):undefined}>
                      <p className="text-xs font-semibold">Your submitted answer</p>
                      {currentQuestion.student_selected_options !== undefined ? (
                        currentQuestion.student_selected_options.length > 0 ? (
                          <ul className="mt-2 list-inside list-disc space-y-1 text-sm text-slate-200">
                            {currentQuestion.student_selected_options.map((option, index) => <li key={index}>{option}</li>)}
                          </ul>
                        ) : (
                          <p className="mt-2 text-sm text-slate-200">Not attempted</p>
                        )
                      ) : (
                        <p className="mt-2 whitespace-pre-wrap text-sm text-slate-200">{currentQuestion.student_answer?.trim() || (currentQuestion.student_answer_image_url ? "Image answer submitted" : "Not attempted")}</p>
                      )}
                      {currentQuestion.student_answer_image_url && <StudentReportImage url={currentQuestion.student_answer_image_url} alt="Your submitted answer image" />}
                    </div>
                    <div className="rounded-lg border border-slate-500/35 bg-slate-800/85 p-4">
                      <p className="text-xs font-semibold text-slate-300">Expected / correct answer</p>
                      {currentQuestion.correct_options && currentQuestion.correct_options.length > 0 ? (
                        <ul className="mt-2 list-inside list-disc space-y-1 text-sm text-slate-200">
                          {currentQuestion.correct_options.map((option, index) => <li key={index}>{option}</li>)}
                        </ul>
                      ) : (
                        <p className="mt-2 whitespace-pre-wrap text-sm text-slate-200">{currentQuestion.correct_answer?.trim() || "No model answer provided"}</p>
                      )}
                      {currentQuestion.expected_answer_image_url && <StudentReportImage url={currentQuestion.expected_answer_image_url} alt="Expected answer image" />}
                    </div>
                  </div>
                  {currentQuestion.rubric_scores && currentQuestion.rubric_scores.length > 0 && (
                    <div className="mt-4 rounded-lg border border-white/10 bg-slate-800 p-4">
                      <p className="text-sm font-semibold text-slate-200">Rubric breakdown</p>
                      <div className="mt-3 space-y-2">
                        {currentQuestion.rubric_scores.map((rubric, index) => (
                          <div key={index} className="flex flex-wrap justify-between gap-3 text-sm">
                            <div>
                              <p className="font-medium">{rubric.criterion}</p>
                              {rubric.description && <p className="text-xs text-slate-400">{rubric.description}</p>}
                            </div>
                            <p className="tabular-nums"><span className="rounded-md px-1.5 py-0.5" style={getExactScoreStyle(rubric.awarded_marks, rubric.max_marks)}>{rubric.awarded_marks}</span> / {rubric.max_marks}</p>
                          </div>
                        ))}
                      </div>
                    </div>
                  )}
                  {currentQuestion.examiner_feedback && (
                    <div className="mt-4 rounded-lg border border-blue-400/20 bg-blue-500/5 p-4">
                      <p className="text-sm font-semibold text-blue-300">Examiner feedback</p>
                      <p className={`mt-2 rounded-lg border p-3 whitespace-pre-wrap text-sm ${getReviewToneClass(getReviewTone(currentQuestion.examiner_feedback))}`}>{currentQuestion.examiner_feedback}</p>
                    </div>
                  )}
                  {currentQuestion.image_annotations && currentQuestion.image_annotations.length > 0 && (
                    <div className="mt-4">
                      <p className="text-sm font-semibold text-slate-300">Examiner image annotations</p>
                      <ul className="mt-2 space-y-2">
                        {currentQuestion.image_annotations.map((annotation, index) => (
                          <li key={index} className={`rounded-lg border p-3 text-sm ${getReviewToneClass(getReviewTone(annotation.annotation_type, annotation.text))}`}>
                            <span className="font-semibold capitalize">{annotation.annotation_type}</span>
                            {" · "}position {annotation.x.toFixed(1)}%, {annotation.y.toFixed(1)}%
                            <p className="mt-1">{annotation.text}</p>
                          </li>
                        ))}
                      </ul>
                    </div>
                  )}
                </article>
              ) : (
                <p className="mt-5 text-sm text-slate-400">No question-wise evaluation is available.</p>
              )}
              <div className="mt-6 flex flex-wrap items-center justify-between gap-3 border-t border-white/10 pt-4">
                <button type="button" onClick={() => setQuestionIndex((index) => Math.max(0, index - 1))} disabled={questionIndex === 0} className="rounded-lg border border-white/20 px-4 py-2 text-sm disabled:opacity-40">Previous Question</button>
                <span className="text-xs text-slate-400">{questionCount ? `Question ${questionIndex + 1} of ${questionCount}` : "No questions"}</span>
                <button type="button" onClick={() => setQuestionIndex((index) => Math.min(questionCount - 1, index + 1))} disabled={questionIndex >= questionCount - 1} className="rounded-lg bg-blue-600 px-4 py-2 text-sm font-semibold disabled:opacity-40">Next Question</button>
              </div>
            </section>
          </>
        ) : null}
      </div>
    </main>
  );
}
