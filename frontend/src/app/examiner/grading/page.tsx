"use client";
import { formatISTDateTime } from "@/lib/utils";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";

const API_URL =
  process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

interface PendingAnswer {
  answer_id: number;
  session_id: number;
  question_id: number;
  student_id: number;
  student_name?: string;
  exam_id: number;
  exam_title?: string;
  creator_name?: string | null;
  creator_role?: string | null;
  assigned_by_name?: string | null;
  assigned_by_role?: string | null;
  submitted_at?: string | null;
  question_text: string;
  question_type: string;
  difficulty?: string | null;
  expected_answer?: string | null;
  model_answer_text?: string | null;
  answer_text?: string | null;
  image_path?: string | null;
  face_photo_url?: string | null;
  marks: number;
  awarded_marks?: number | null;
  result_published?: boolean;
  ai_suggested_marks?: number | null;
  ai_justification?: string | null;
  ai_matched_points?: string[] | null;
  ai_missed_points?: string[] | null;
  ai_model?: string | null;
  examiner_feedback?: string | null;
  image_annotations?: ImageAnnotation[] | null;
  rubric_scores?: RubricScore[] | null;
}

interface RubricScore {
  criterion: string;
  description?: string | null;
  max_marks: number;
  awarded_marks: number;
}

interface ImageAnnotation {
  annotation_type: "highlight" | "comment";
  x: number;
  y: number;
  width: number;
  height: number;
  text: string;
}

interface GradingSuggestion {
  suggested_marks: number;
  justification: string;
  matched_points: string[];
  missed_points: string[];
}

export default function ExaminerGradingPage() {
  const router = useRouter();

  const [answers, setAnswers] = useState<PendingAnswer[]>([]);
  const [gradedAnswers, setGradedAnswers] = useState<PendingAnswer[]>([]);
  const [searchTerm, setSearchTerm] = useState("");
  const [sortBy, setSortBy] = useState("exam");
  const [staffRole, setStaffRole] = useState<"admin" | "examiner">("examiner");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");

  const [selectedAnswer, setSelectedAnswer] =
    useState<PendingAnswer | null>(null);

  const [suggestion, setSuggestion] =
    useState<GradingSuggestion | null>(null);

  const [suggestionLoading, setSuggestionLoading] = useState(false);
  const [markRevisionInfo, setMarkRevisionInfo] = useState<{
    revisions_used: number;
    revision_limit: number;
    revisions_remaining: number;
    history: Array<{
      revision_number: number;
      revision_type: string;
      marks_snapshot: Array<{ question_id: number; maximum_marks: number | null; awarded_marks: number | null }>;
      revised_by: number;
      created_at: string;
    }>;
  } | null>(null);
  const [saving, setSaving] = useState(false);
  const [publishingSessionId, setPublishingSessionId] = useState<number | null>(null);
  const [awardedMarks, setAwardedMarks] = useState("");
  const [imagePreviewUrl, setImagePreviewUrl] = useState("");
  const [facePhotoUrl, setFacePhotoUrl] = useState("");
  const [examinerFeedback, setExaminerFeedback] = useState("");
  const [imageAnnotations, setImageAnnotations] = useState<ImageAnnotation[]>([]);
  const [rubricScores, setRubricScores] = useState<RubricScore[]>([]);
  const [rubricCriterion, setRubricCriterion] = useState("");
  const [rubricDescription, setRubricDescription] = useState("");
  const [rubricMaximum, setRubricMaximum] = useState("");
  const [rubricAwarded, setRubricAwarded] = useState("");
  const [selectedForBulk, setSelectedForBulk] = useState<number[]>([]);
  const [bulkMarks, setBulkMarks] = useState<Record<number, string>>({});
  const [annotationType, setAnnotationType] = useState<"highlight" | "comment">("comment");
  const [annotationX, setAnnotationX] = useState("50");
  const [annotationY, setAnnotationY] = useState("50");
  const [annotationWidth, setAnnotationWidth] = useState("15");
  const [annotationHeight, setAnnotationHeight] = useState("10");
  const [annotationText, setAnnotationText] = useState("");

  const getHeaders = useCallback(() => {
    const token = localStorage.getItem("examguard_access_token");

    if (!token) {
      router.replace("/login");
      return null;
    }

    return {
      Authorization: `Bearer ${token}`,
      "Content-Type": "application/json",
    };
  }, [router]);

  const loadPendingAnswers = useCallback(async (quiet = false) => {
    if (!quiet) setLoading(true);
    setError("");

    try {
      const headers = getHeaders();
      if (!headers) return;

      const [pendingResponse, gradedResponse, profileResponse] = await Promise.all([
        fetch(`${API_URL}/grading/pending`, { method: "GET", headers, cache: "no-store" }),
        fetch(`${API_URL}/grading/graded`, { method: "GET", headers, cache: "no-store" }),
        fetch(`${API_URL}/users/me`, { method: "GET", headers, cache: "no-store" }),
      ]);

      if ([pendingResponse, gradedResponse, profileResponse].some((response) => response.status === 401 || response.status === 403)) {
        router.replace("/login");
        return;
      }
      if (!pendingResponse.ok || !gradedResponse.ok || !profileResponse.ok) {
        throw new Error("Unable to load pending and previously graded answers.");
      }

      const [pendingData, gradedData, profile] = await Promise.all([
        pendingResponse.json(), gradedResponse.json(), profileResponse.json(),
      ]);
      const pendingList = Array.isArray(pendingData) ? pendingData : pendingData.answers;
      const gradedList = Array.isArray(gradedData) ? gradedData : gradedData.answers;
      if (!Array.isArray(pendingList) || !Array.isArray(gradedList)) {
        throw new Error("Unexpected grading data returned by the server.");
      }
      setStaffRole(profile.role === "admin" ? "admin" : "examiner");
      setAnswers(pendingList);
      setGradedAnswers(gradedList);
    } catch (err) {
      setError(
        err instanceof Error
          ? err.message
          : "Unable to load answers."
      );
    } finally {
      if (!quiet) setLoading(false);
    }
  }, [getHeaders, router]);

  useEffect(() => {
    loadPendingAnswers();
  }, [loadPendingAnswers]);

  useEffect(() => {
    const refresh = () => { if (document.visibilityState === "visible") void loadPendingAnswers(true); };
    const timer = window.setInterval(refresh, 5000);
    window.addEventListener("focus", refresh);
    return () => { window.clearInterval(timer); window.removeEventListener("focus", refresh); };
  }, [loadPendingAnswers]);

  useEffect(() => {
    if (!selectedAnswer?.face_photo_url) {
      setFacePhotoUrl("");
      return;
    }
    let cancelled = false;
    let objectUrl: string | null = null;
    const token = localStorage.getItem("examguard_access_token");
    if (!token) return;
    fetch(API_URL + selectedAnswer.face_photo_url, {
      headers: { Authorization: "Bearer " + token },
      cache: "no-store",
    }).then(async (response) => {
      if (!response.ok) throw new Error("Unable to load the candidate face photo.");
      return response.blob();
    }).then((blob) => {
      objectUrl = URL.createObjectURL(blob);
      if (!cancelled) setFacePhotoUrl(objectUrl);
      else URL.revokeObjectURL(objectUrl);
    }).catch(() => { if (!cancelled) setFacePhotoUrl(""); });
    return () => { cancelled = true; if (objectUrl) URL.revokeObjectURL(objectUrl); };
  }, [selectedAnswer?.face_photo_url]);

  useEffect(() => {
    if (!selectedAnswer?.image_path) {
      setImagePreviewUrl("");
      return;
    }

    let cancelled = false;
    let objectUrl: string | null = null;
    const token = localStorage.getItem("examguard_access_token");

    if (!token) return;

    fetch(`${API_URL}/grading/answers/${selectedAnswer.answer_id}/image`, {
      headers: { Authorization: `Bearer ${token}` },
      cache: "no-store",
    })
      .then(async (response) => {
        if (!response.ok) {
          throw new Error("Unable to load the uploaded answer image.");
        }
        return response.blob();
      })
      .then((blob) => {
        objectUrl = URL.createObjectURL(blob);
        if (!cancelled) setImagePreviewUrl(objectUrl);
        else URL.revokeObjectURL(objectUrl);
      })
      .catch((imageError) => {
        if (!cancelled) {
          setImagePreviewUrl("");
          setError(imageError instanceof Error ? imageError.message : "Unable to load answer image.");
        }
      });

    return () => {
      cancelled = true;
      if (objectUrl) URL.revokeObjectURL(objectUrl);
    };
  }, [selectedAnswer?.answer_id, selectedAnswer?.image_path]);

  useEffect(() => {
    if (!selectedAnswer) {
      setMarkRevisionInfo(null);
      return;
    }
    let cancelled = false;
    const headers = getHeaders();
    if (!headers) return;
    fetch(`${API_URL}/grading/answers/${selectedAnswer.answer_id}/mark-revisions`, {
      headers,
      cache: "no-store",
    }).then(async (response) => {
      const data = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(data.detail || "Unable to load mark revision history.");
      if (!cancelled) setMarkRevisionInfo(data);
    }).catch((err) => {
      if (!cancelled) setError(err instanceof Error ? err.message : "Unable to load mark revision history.");
    });
    return () => { cancelled = true; };
  }, [selectedAnswer?.answer_id, getHeaders]);

  function openAnswer(answer: PendingAnswer) {
    setSelectedAnswer(answer);
    setMarkRevisionInfo(null);

    const hasSavedAISuggestion =
      answer.ai_suggested_marks !== null &&
      answer.ai_suggested_marks !== undefined;

    setSuggestion(
      hasSavedAISuggestion
        ? {
            suggested_marks: answer.ai_suggested_marks as number,
            justification: answer.ai_justification || "No justification was saved.",
            matched_points: answer.ai_matched_points || [],
            missed_points: answer.ai_missed_points || [],
          }
        : null
    );

    setAwardedMarks(
      answer.awarded_marks !== null && answer.awarded_marks !== undefined
        ? String(answer.awarded_marks)
        : hasSavedAISuggestion
          ? String(answer.ai_suggested_marks)
          : ""
    );
    setExaminerFeedback(answer.examiner_feedback || "");
    setImageAnnotations(answer.image_annotations || []);
    setRubricScores(answer.rubric_scores || []);
    setRubricCriterion("");
    setRubricDescription("");
    setRubricMaximum("");
    setRubricAwarded("");
    setAnnotationText("");
    setError("");
    setMessage("");
  }

  function toggleBulkSelection(answer: PendingAnswer, checked: boolean) {
    if (checked) {
      const selected = answers.filter((item) => selectedForBulk.includes(item.answer_id));
      if (selected.length > 0 && selected[0].session_id !== answer.session_id) {
        setError("Bulk grading can include answers from one examination session only.");
        return;
      }
      setSelectedForBulk((current) =>
        current.includes(answer.answer_id) ? current : [...current, answer.answer_id]
      );
      setBulkMarks((current) => ({
        ...current,
        [answer.answer_id]: current[answer.answer_id] ?? "",
      }));
      setError("");
    } else {
      setSelectedForBulk((current) => current.filter((id) => id !== answer.answer_id));
      setBulkMarks((current) => {
        const next = { ...current };
        delete next[answer.answer_id];
        return next;
      });
    }
  }

  async function submitBulkGrades() {
    const selected = answers.filter((answer) =>
      selectedForBulk.includes(answer.answer_id)
    );
    if (selected.length === 0) {
      setError("Select at least one answer for bulk grading.");
      return;
    }
    const sessionId = selected[0].session_id;
    if (selected.some((answer) => answer.session_id !== sessionId)) {
      setError("Bulk grading can include answers from one examination session only.");
      return;
    }

    const grades = [];
    for (const answer of selected) {
      const raw = bulkMarks[answer.answer_id] ?? "";
      const marks = Number(raw);
      if (
        raw.trim() === "" ||
        !Number.isFinite(marks) ||
        marks < 0 ||
        marks > answer.marks
      ) {
        setError(`Enter valid marks between 0 and ${answer.marks} for answer #${answer.answer_id}.`);
        return;
      }
      grades.push({
        answer_id: answer.answer_id,
        awarded_marks: marks,
      });
    }

    setSaving(true);
    setError("");
    setMessage("");
    try {
      const headers = getHeaders();
      if (!headers) return;
      const response = await fetch(
        `${API_URL}/grading/sessions/${sessionId}/bulk-grade`,
        {
          method: "POST",
          headers,
          body: JSON.stringify({ grades }),
        }
      );
      const data = await response.json().catch(() => ({}));
      if (!response.ok) {
        throw new Error(data.detail || "Unable to save bulk grading.");
      }
      setMessage(`${data.graded_answer_count} answers were graded successfully.`);
      setSelectedForBulk([]);
      setBulkMarks({});
      await loadPendingAnswers();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Unable to save bulk grading.");
    } finally {
      setSaving(false);
    }
  }

  async function requestAISuggestion() {
    if (!selectedAnswer) return;

    setError("");
    setMessage("");
    setSuggestion(null);
    setSuggestionLoading(true);

    try {
      const headers = getHeaders();
      if (!headers) return;

      const response = await fetch(
        `${API_URL}/grading/answers/${selectedAnswer.answer_id}/ai-suggestion`,
        {
          method: "POST",
          headers,
        }
      );

      const data = await response.json().catch(() => ({}));

      if (!response.ok) {
        throw new Error(
          data.detail || "Unable to generate AI grading suggestion."
        );
      }

      setSuggestion(data);
      setAwardedMarks(String(data.suggested_marks));
    } catch (err) {
      setError(
        err instanceof Error
          ? err.message
          : "AI grading suggestion failed."
      );
    } finally {
      setSuggestionLoading(false);
    }
  }

  async function saveFinalMarks() {
    if (!selectedAnswer) return;

    const marks = Number(awardedMarks);

    if (
      awardedMarks.trim() === "" ||
      !Number.isFinite(marks) ||
      marks < 0 ||
      marks > selectedAnswer.marks
    ) {
      setError(
        `Enter marks between 0 and ${selectedAnswer.marks}.`
      );
      return;
    }

    setSaving(true);
    setError("");
    setMessage("");

    try {
      const headers = getHeaders();
      if (!headers) return;

      const response = await fetch(
        `${API_URL}/grading/answers/${selectedAnswer.answer_id}/grade`,
        {
          method: "POST",
          headers,
          body: JSON.stringify({
            awarded_marks: marks,
            examiner_feedback: examinerFeedback.trim() || null,
            image_annotations: imageAnnotations,
            rubric_scores: rubricScores,
          }),
        }
      );

      const data = await response.json().catch(() => ({}));

      if (!response.ok) {
        throw new Error(
          data.detail || "Unable to save final marks."
        );
      }

      setMessage("Final marks saved successfully.");
      setSelectedAnswer(null);
      setSuggestion(null);
      setAwardedMarks("");
      setExaminerFeedback("");
      setImageAnnotations([]);
      setRubricScores([]);

      await loadPendingAnswers();
    } catch (err) {
      setError(
        err instanceof Error
          ? err.message
          : "Unable to save final marks."
      );
    } finally {
      setSaving(false);
    }
  }

  async function publishSessionResult(sessionId: number) {
    setPublishingSessionId(sessionId);
    setError("");
    setMessage("");
    try {
      const headers = getHeaders();
      if (!headers) return;
      const response = await fetch(`${API_URL}/grading/sessions/${sessionId}/publish`, {
        method: "POST",
        headers,
        body: JSON.stringify({}),
      });
      const data = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(data.detail || "Unable to publish this result.");
      setMessage(data.published ? "Results were published together to the eligible student group." : "The result is evaluated. Publication is waiting for the examination-wide completion, evaluation and timing conditions.");
      await loadPendingAnswers();
    } catch (publishError) {
      setError(publishError instanceof Error ? publishError.message : "Unable to publish this result.");
    } finally {
      setPublishingSessionId(null);
    }
  }

  const sortAnswers = (items: PendingAnswer[]) => [...items]
    .filter((answer) => !searchTerm.trim() || [
      answer.exam_title, answer.student_name, answer.question_text,
      answer.creator_name, answer.assigned_by_name, answer.question_type,
    ].some((value) => String(value || "").toLowerCase().includes(searchTerm.trim().toLowerCase())))
    .sort((a, b) => {
      if (sortBy === "student") return String(a.student_name || "").localeCompare(String(b.student_name || ""));
      if (sortBy === "question") return a.question_text.localeCompare(b.question_text);
      if (sortBy === "marks-low") return a.marks - b.marks;
      if (sortBy === "marks-high") return b.marks - a.marks;
      if (sortBy === "oldest") return String(a.submitted_at || "").localeCompare(String(b.submitted_at || ""));
      if (sortBy === "newest") return String(b.submitted_at || "").localeCompare(String(a.submitted_at || ""));
      return String(a.exam_title || "").localeCompare(String(b.exam_title || ""));
    });
  const visibleAnswers = sortAnswers(answers);
  const visibleGradedAnswers = sortAnswers(gradedAnswers);
  const questionGroups = visibleAnswers.reduce<Record<string, PendingAnswer[]>>(
    (groups, answer) => {
      const key = `${answer.exam_id}-${answer.question_id}`;
      if (!groups[key]) groups[key] = [];
      groups[key].push(answer);
      return groups;
    },
    {}
  );

  return (
    <main className="min-h-screen bg-slate-950 text-white">
      <header className="border-b border-white/10 bg-slate-900">
        <div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-4 px-6 py-5">
          <div>
            <Link
              href={staffRole === "admin" ? "/admin/dashboard" : "/examiner/dashboard"}
              className="text-2xl font-bold"
            >
              ExamGuard <span className="text-blue-400">AI</span>
            </Link>

            <p className="mt-1 text-sm text-slate-400">
              {staffRole === "admin" ? "Admin / Answer Grading" : "Examiner / Answer Grading"}
            </p>
          </div>

          <Link
            href={staffRole === "admin" ? "/admin/dashboard" : "/examiner/dashboard"}
            className="rounded-lg border border-white/20 px-4 py-2 text-sm transition hover:bg-white/10"
          >
            ← Dashboard
          </Link>
        </div>
      </header>

      <div className="mx-auto max-w-7xl px-6 py-10">
        <h1 className="text-3xl font-bold">
          Answer Grading
        </h1>

        <p className="mt-2 text-slate-400">
          Review answers from examinations you created and approve the final marks.
          AI suggestions for written and image answers are optional and must be checked before saving.
        </p>

        {error && (
          <div
            role="alert"
            className="mt-6 rounded-xl border border-red-500/30 bg-red-500/10 px-5 py-4 text-sm text-red-300"
          >
            {error}
          </div>
        )}

        {message && (
          <div
            role="status"
            className="mt-6 rounded-xl border border-green-500/30 bg-green-500/10 px-5 py-4 text-sm text-green-300"
          >
            {message}
          </div>
        )}

        <section className="mt-8 rounded-2xl border border-white/10 bg-slate-900 p-6">
          <div className="flex flex-wrap items-center justify-between gap-4">
            <div>
              <h2 className="text-xl font-bold">
                Answers Awaiting Grading
              </h2>

              <p className="mt-1 text-sm text-slate-400">
                {visibleAnswers.length} of {answers.length} answer(s) pending
              </p>
            </div>

            {selectedForBulk.length > 0 && (
              <button
                type="button"
                onClick={submitBulkGrades}
                disabled={saving}
                className="rounded-lg bg-green-600 px-4 py-2 text-sm font-semibold hover:bg-green-500 disabled:opacity-50"
              >
                {saving ? "Saving..." : `Submit ${selectedForBulk.length} selected grades`}
              </button>
            )}
            <div className="flex flex-wrap gap-3">
              <input type="search" value={searchTerm} onChange={(event) => setSearchTerm(event.target.value)} placeholder="Search exam, student, question, creator, or assigner" aria-label="Search grading answers" className="rounded-lg border border-white/15 bg-slate-800 px-3 py-2 text-sm text-white" />
              <select value={sortBy} onChange={(event) => setSortBy(event.target.value)} aria-label="Sort grading answers" className="rounded-lg border border-white/15 bg-slate-800 px-3 py-2 text-sm text-white">
                <option value="exam">Examination name</option><option value="student">Student name</option><option value="question">Question text</option><option value="oldest">Oldest submitted</option><option value="newest">Newest submitted</option><option value="marks-low">Lowest maximum marks</option><option value="marks-high">Highest maximum marks</option>
              </select>
                          <button
              type="button"
              onClick={() => void loadPendingAnswers()}
              disabled={loading}
              className="rounded-lg border border-white/20 px-4 py-2 text-sm transition hover:bg-white/10 disabled:opacity-50"
            >
              Refresh
            </button>
            </div>
          </div>

          {loading ? (
            <p className="py-10 text-center text-slate-400">
              Loading answers...
            </p>
          ) : visibleAnswers.length === 0 ? (
            <p className="py-10 text-center text-slate-400">
              {answers.length === 0 ? "No answers are currently awaiting grading." : "No answers match your search."}
            </p>
          ) : (
            <div className="mt-6 space-y-4">
              {Object.entries(questionGroups).map(([groupKey, group]) => (
                <div key={groupKey} className="rounded-xl border border-white/10 bg-slate-900/50 p-4">
                  <h3 className="mb-3 font-semibold text-blue-300">
                    {group[0].question_text}
                  </h3>
                  <div className="space-y-4">
                  {group.map((answer) => (
                <article
                  key={answer.answer_id}
                  className="rounded-xl border border-white/10 bg-slate-800/60 p-5"
                >
                  <div className="flex flex-wrap items-start justify-between gap-4">
                    <label className="flex items-center gap-2 text-xs text-slate-400">
                      <input
                        type="checkbox"
                        checked={selectedForBulk.includes(answer.answer_id)}
                        onChange={(event) => toggleBulkSelection(answer, event.target.checked)}
                        aria-label={`Select answer ${answer.answer_id} for bulk grading`}
                      />
                      Bulk select
                    </label>
                    {selectedForBulk.includes(answer.answer_id) && (
                      <label className="text-xs text-slate-400">
                        Marks
                        <input
                          type="number"
                          min="0"
                          max={answer.marks}
                          step="0.01"
                          value={bulkMarks[answer.answer_id] ?? ""}
                          onChange={(event) => setBulkMarks((current) => ({
                            ...current,
                            [answer.answer_id]: event.target.value,
                          }))}
                          className="ml-2 w-24 rounded-lg border border-slate-700 bg-slate-900 px-2 py-1 text-white"
                        />
                      </label>
                    )}
                    <div className="min-w-0 flex-1">
                      <h3 className="font-semibold">
                        {answer.exam_title || `Examination #${answer.exam_id}`}
                      </h3>

                      <p className="mt-1 text-sm text-slate-400">
                        Student:{" "}
                        {answer.student_name ||
                          `Student #${answer.student_id}`}
                      </p>

                      <p className="mt-1 text-xs text-slate-400">
                        Created by: {answer.creator_name || "Unknown"} · Assigned by: {answer.assigned_by_name || "Unknown"}
                      </p>

                      <p className="mt-1 text-sm text-slate-400">
                        Question #{answer.question_id} ·{" "}
                        {answer.question_type} ·{" "}
                        {answer.marks} marks
                      </p>

                      <p className="mt-3 line-clamp-3 text-sm text-slate-300">
                        {answer.question_text}
                      </p>

                      <p className="mt-2 text-xs text-slate-500">
                        {answer.awarded_marks === null ||
                        answer.awarded_marks === undefined
                          ? "Not graded"
                          : `Current marks: ${answer.awarded_marks}`}
                      </p>
                    </div>

                    {staffRole === "examiner" && (
                      <button
                        type="button"
                        onClick={() => openAnswer(answer)}
                        className="rounded-lg bg-blue-600 px-4 py-2 text-sm font-semibold transition hover:bg-blue-500"
                      >
                        Review Answer
                      </button>
                    )}
                  </div>
                </article>
                  ))}
                  </div>
                </div>
              ))}
            </div>
          )}
        </section>

        <section className="mt-8 rounded-2xl border border-white/10 bg-slate-900 p-6">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <h2 className="text-xl font-bold">Previously Graded Answers</h2>
              <p className="mt-1 text-sm text-slate-400">Review existing marks and use the remaining permitted revisions before or after results are published.</p>
            </div>
            <span className="text-sm text-slate-400">{visibleGradedAnswers.length} of {gradedAnswers.length} graded answer(s)</span>
          </div>
          {visibleGradedAnswers.length === 0 ? (
            <p className="py-8 text-center text-slate-400">No subjective answers have been graded yet.</p>
          ) : (
            <div className="mt-4 space-y-3">
              {visibleGradedAnswers.map((answer) => (
                <article key={answer.answer_id} className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-white/10 bg-slate-800/50 p-4">
                  <div className="min-w-0 flex-1">
                    <p className="text-xs text-cyan-300">{answer.exam_title} · {answer.student_name || `Student #${answer.student_id}`}</p>
                    <p className="mt-1 text-xs text-slate-400">Created by: {answer.creator_name || "Unknown"} · Assigned by: {answer.assigned_by_name || "Unknown"}</p>
                    <p className="mt-1 line-clamp-2 text-sm">{answer.question_text}</p>
                    <p className="mt-2 text-xs text-slate-400">Final marks: {answer.awarded_marks} / {answer.marks}</p>
                    <p className="mt-1 text-xs text-slate-400">{answer.result_published ? "Result published" : "Result not yet published"}</p>
                  </div>
                  <div className="flex flex-wrap gap-2">
                    {staffRole === "examiner" && (
                      <button type="button" onClick={() => openAnswer(answer)} className="rounded-lg border border-cyan-500/40 px-4 py-2 text-xs font-semibold text-cyan-300 hover:bg-cyan-500/10">Review / Revise</button>
                    )}
                    {staffRole === "examiner" && !answer.result_published && (
                      <button type="button" onClick={() => void publishSessionResult(answer.session_id)} disabled={publishingSessionId === answer.session_id} className="rounded-lg bg-green-600 px-4 py-2 text-xs font-semibold text-white hover:bg-green-500 disabled:opacity-50">
                        {publishingSessionId === answer.session_id ? "Publishing..." : "Check Group Release"}
                      </button>
                    )}
                  </div>
                </article>
              ))}
            </div>
          )}
        </section>

        {staffRole === "examiner" && selectedAnswer && (
          <section className="mt-8 rounded-2xl border border-blue-500/30 bg-slate-900 p-6">
            <div className="flex flex-wrap items-center justify-between gap-4">
              <h2 className="text-xl font-bold">
                Review Student Answer
              </h2>

              <button
                type="button"
                onClick={() => {
                  setSelectedAnswer(null);
                  setSuggestion(null);
                  setAwardedMarks("");
                  setExaminerFeedback("");
                  setImageAnnotations([]);
                  setRubricScores([]);
                }}
                className="rounded-lg border border-white/20 px-4 py-2 text-sm hover:bg-white/10"
              >
                Close
              </button>
            </div>

            <div className="mt-6 flex justify-end">
              {selectedAnswer.face_photo_url && (
                <figure className="w-28 rounded-lg border border-white/10 bg-slate-800 p-2 text-center">
                  {facePhotoUrl ? <img src={facePhotoUrl} alt="Candidate face captured before the examination" className="h-24 w-full rounded object-cover" /> : <div className="flex h-24 items-center justify-center text-xs text-slate-400">Loading photo...</div>}
                  <figcaption className="mt-1 text-[10px] text-slate-400">Candidate photo</figcaption>
                </figure>
              )}
            </div>
            <div className="mt-2 space-y-5">
              <div>
                <p className="text-sm font-semibold text-slate-400">
                  Examination
                </p>
                <p className="mt-1">
                  {selectedAnswer.exam_title ||
                    `Examination #${selectedAnswer.exam_id}`}
                </p>
                <p className="mt-1 text-xs text-slate-400">
                  Created by: {selectedAnswer.creator_name || "Unknown"} · Assigned by: {selectedAnswer.assigned_by_name || "Unknown"}
                </p>
              </div>

              <div>
                <p className="text-sm font-semibold text-slate-400">
                  Question
                </p>
                <p className="mt-1 whitespace-pre-wrap">
                  {selectedAnswer.question_text}
                </p>
              </div>

              {selectedAnswer.expected_answer && (
                <div>
                  <p className="text-sm font-semibold text-slate-400">Expected Answer</p>
                  <p className="mt-1 whitespace-pre-wrap rounded-lg bg-slate-800/70 p-3 text-sm text-slate-300">{selectedAnswer.expected_answer}</p>
                </div>
              )}
              {selectedAnswer.model_answer_text && (
                <div>
                  <p className="text-sm font-semibold text-slate-400">Model Answer</p>
                  <p className="mt-1 whitespace-pre-wrap rounded-lg bg-slate-800/70 p-3 text-sm text-slate-300">{selectedAnswer.model_answer_text}</p>
                </div>
              )}
              <div>
                <p className="text-sm font-semibold text-slate-400">
                  Student Answer
                </p>

                {selectedAnswer.answer_text && (
                  <div className="mt-2 whitespace-pre-wrap rounded-lg bg-slate-800 p-4 text-slate-200">
                    {selectedAnswer.answer_text}
                  </div>
                )}
                {selectedAnswer.image_path && (
                  <div className="mt-3 rounded-lg bg-slate-800 p-4">
                    {imagePreviewUrl ? (
                      <div className="relative inline-block max-w-full">
                        <img
                          src={imagePreviewUrl}
                          alt="Uploaded handwritten examination answer"
                          className="max-h-[32rem] w-full rounded-lg object-contain"
                        />
                        {imageAnnotations.map((annotation, index) => (
                          <div
                            key={index}
                            title={annotation.text}
                            className={annotation.annotation_type === "highlight"
                              ? "pointer-events-none absolute border-2 border-amber-400 bg-amber-300/10"
                              : "pointer-events-none absolute -translate-x-1/2 -translate-y-1/2 rounded-full border-2 border-red-400 bg-red-500/30 px-2 py-1 text-[10px] text-white"}
                            style={{
                              left: `${annotation.x}%`,
                              top: `${annotation.y}%`,
                              width: annotation.annotation_type === "highlight" ? `${annotation.width}%` : "auto",
                              height: annotation.annotation_type === "highlight" ? `${annotation.height}%` : "auto",
                            }}
                          >
                            {annotation.annotation_type === "comment" ? index + 1 : null}
                          </div>
                        ))}
                      </div>
                    ) : (
                      <p className="text-sm text-slate-400">Loading uploaded answer image...</p>
                    )}
                  </div>
                )}
                {!selectedAnswer.answer_text && !selectedAnswer.image_path && (
                  <p className="mt-2 text-slate-400">
                    No text or image answer was submitted.
                  </p>
                )}
              </div>

              <div className="rounded-xl border border-white/10 bg-slate-800/60 p-5">
                <p className="text-sm text-slate-400">
                  Maximum marks
                </p>

                <p className="mt-1 text-2xl font-bold">
                  {selectedAnswer.marks}
                </p>
              </div>

              {selectedAnswer.question_type === "short_answer" ||
              selectedAnswer.question_type === "long_answer" ||
              selectedAnswer.question_type === "image_upload" ? (
                <div>
                  <button
                    type="button"
                    onClick={requestAISuggestion}
                    disabled={suggestionLoading}
                    className="rounded-lg border border-purple-400/40 bg-purple-500/10 px-5 py-3 font-semibold text-purple-300 transition hover:bg-purple-500/20 disabled:opacity-50"
                  >
                    {suggestionLoading
                      ? "Generating AI Suggestion..."
                      : suggestion
                        ? "Regenerate AI Grading Suggestion"
                        : "Get AI Grading Suggestion"}
                  </button>

                  <p className="mt-2 text-xs text-slate-500">
                    AI suggestions are advisory. The examiner must decide
                    and save the final marks.
                  </p>
                </div>
              ) : (
                <p className="text-sm text-slate-400">
                  AI suggestions are not available for this answer type. Review it and enter the marks yourself.
                </p>
              )}

              {suggestion && (
                <div className="space-y-4 rounded-xl border border-purple-400/30 bg-purple-500/5 p-5">
                  <h3 className="font-semibold text-purple-300">
                    AI Grading Suggestion
                  </h3>

                  <div>
                    <p className="text-sm text-slate-400">
                      Suggested marks
                    </p>
                    <p className="mt-1 text-2xl font-bold">
                      {suggestion.suggested_marks} / {selectedAnswer.marks}
                    </p>
                  </div>

                  <div>
                    <p className="text-sm font-semibold text-slate-300">
                      Justification
                    </p>
                    <p className="mt-1 whitespace-pre-wrap text-sm text-slate-300">
                      {suggestion.justification}
                    </p>
                  </div>

                  <div>
                    <p className="font-semibold text-green-300">
                      Matched points
                    </p>

                    {suggestion.matched_points.length ? (
                      <ul className="mt-2 list-disc space-y-1 pl-5 text-sm text-slate-300">
                        {suggestion.matched_points.map((point, index) => (
                          <li key={index}>{point}</li>
                        ))}
                      </ul>
                    ) : (
                      <p className="mt-1 text-sm text-slate-400">
                        No matched points identified.
                      </p>
                    )}
                  </div>

                  <div>
                    <p className="font-semibold text-amber-300">
                      Missed points
                    </p>

                    {suggestion.missed_points.length ? (
                      <ul className="mt-2 list-disc space-y-1 pl-5 text-sm text-slate-300">
                        {suggestion.missed_points.map((point, index) => (
                          <li key={index}>{point}</li>
                        ))}
                      </ul>
                    ) : (
                      <p className="mt-1 text-sm text-slate-400">
                        No missed points identified.
                      </p>
                    )}
                  </div>
                </div>
              )}

              <div className="rounded-xl border border-white/10 bg-slate-800/50 p-4">
                <div className="flex flex-wrap items-center justify-between gap-3">
                  <h3 className="font-semibold">Mark Revision History</h3>
                  <span className="text-xs text-cyan-300">
                    {markRevisionInfo ? `${markRevisionInfo.revisions_used}/3 paper revisions used · ${markRevisionInfo.revisions_remaining} remaining` : "Loading history..."}
                  </span>
                </div>
                {markRevisionInfo?.history?.length ? (
                  <div className="mt-3 space-y-2">
                    {markRevisionInfo.history.map((revision) => (
                      <div key={revision.revision_number} className="rounded-lg bg-slate-900 p-3 text-xs text-slate-300">
                        <p className="font-semibold">Revision {revision.revision_number}: {revision.revision_type.replaceAll("_", " ")}</p>
                        <p className="mt-1 text-slate-500">{formatISTDateTime(revision.created_at)} · Staff account #{revision.revised_by}</p>
                        <div className="mt-2 grid gap-1 sm:grid-cols-2">
                          {revision.marks_snapshot.map((item) => (
                            <p key={item.question_id}>Question {item.question_id}: {item.awarded_marks ?? "—"} / {item.maximum_marks ?? "—"}</p>
                          ))}
                        </div>
                      </div>
                    ))}
                  </div>
                ) : (
                  <p className="mt-2 text-xs text-slate-400">No paper mark revisions have been recorded.</p>
                )}
              </div>

              <div>
                <label
                  htmlFor="awardedMarks"
                  className="mb-2 block text-sm font-semibold"
                >
                  Final marks awarded by examiner
                </label>

                <input
                  id="awardedMarks"
                  type="number"
                  min="0"
                  max={selectedAnswer.marks}
                  step="0.01"
                  value={awardedMarks}
                  onChange={(event) =>
                    setAwardedMarks(event.target.value)
                  }
                  placeholder="Enter final marks"
                  className="w-full max-w-sm rounded-lg border border-slate-700 bg-slate-800 px-4 py-3 outline-none focus:border-blue-500"
                />

                <p className="mt-2 text-xs text-slate-500">
                  You can accept, modify, or ignore the AI suggestion.
                </p>
              </div>

              <div className="rounded-xl border border-white/10 bg-slate-800/60 p-5">
                <h3 className="font-semibold">Rubric-based marks breakdown</h3>
                <p className="mt-1 text-xs text-slate-400">
                  Add criteria whose maximum marks total the question maximum. The awarded marks across criteria must equal the final score.
                </p>
                <div className="mt-4 grid gap-3 sm:grid-cols-2">
                  <label className="text-sm">
                    Criterion
                    <input
                      value={rubricCriterion}
                      onChange={(event) => setRubricCriterion(event.target.value)}
                      maxLength={200}
                      placeholder="e.g. Concept accuracy"
                      className="mt-2 w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-2"
                    />
                  </label>
                  <label className="text-sm">
                    Description (optional)
                    <input
                      value={rubricDescription}
                      onChange={(event) => setRubricDescription(event.target.value)}
                      maxLength={1000}
                      placeholder="What should this criterion assess?"
                      className="mt-2 w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-2"
                    />
                  </label>
                  <label className="text-sm">
                    Maximum marks
                    <input
                      type="number"
                      min="0.01"
                      step="0.01"
                      value={rubricMaximum}
                      onChange={(event) => setRubricMaximum(event.target.value)}
                      className="mt-2 w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-2"
                    />
                  </label>
                  <label className="text-sm">
                    Awarded marks
                    <input
                      type="number"
                      min="0"
                      step="0.01"
                      value={rubricAwarded}
                      onChange={(event) => setRubricAwarded(event.target.value)}
                      className="mt-2 w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-2"
                    />
                  </label>
                </div>
                <button
                  type="button"
                  onClick={() => {
                    const maximum = Number(rubricMaximum);
                    const awarded = Number(rubricAwarded);
                    const existingMaximum = rubricScores.reduce((sum, item) => sum + item.max_marks, 0);
                    if (
                      !rubricCriterion.trim() ||
                      !Number.isFinite(maximum) ||
                      !Number.isFinite(awarded) ||
                      maximum <= 0 ||
                      awarded < 0 ||
                      awarded > maximum ||
                      existingMaximum + maximum > selectedAnswer.marks + 0.01 ||
                      rubricScores.some((item) => item.criterion.trim().toLowerCase() === rubricCriterion.trim().toLowerCase())
                    ) {
                      setError("Enter a unique rubric criterion with valid marks within the question maximum.");
                      return;
                    }
                    const next = [
                      ...rubricScores,
                      {
                        criterion: rubricCriterion.trim(),
                        description: rubricDescription.trim() || null,
                        max_marks: maximum,
                        awarded_marks: awarded,
                      },
                    ];
                    setRubricScores(next);
                    setAwardedMarks(next.reduce((sum, item) => sum + item.awarded_marks, 0).toFixed(2));
                    setRubricCriterion("");
                    setRubricDescription("");
                    setRubricMaximum("");
                    setRubricAwarded("");
                    setError("");
                  }}
                  className="mt-4 rounded-lg border border-blue-400/30 px-4 py-2 text-sm font-semibold text-blue-300 hover:bg-blue-500/10"
                >
                  Add rubric criterion
                </button>
                {rubricScores.length > 0 && (
                  <div className="mt-4 overflow-x-auto">
                    <table className="w-full min-w-[500px] text-left text-sm">
                      <thead>
                        <tr className="border-b border-white/10 text-slate-400">
                          <th className="py-2">Criterion</th>
                          <th className="py-2">Awarded</th>
                          <th className="py-2">Maximum</th>
                          <th className="py-2">Action</th>
                        </tr>
                      </thead>
                      <tbody>
                        {rubricScores.map((item, index) => (
                          <tr key={`${item.criterion}-${index}`} className="border-b border-white/5">
                            <td className="py-3">
                              <p className="font-medium">{item.criterion}</p>
                              {item.description && <p className="text-xs text-slate-400">{item.description}</p>}
                            </td>
                            <td className="py-3">{item.awarded_marks}</td>
                            <td className="py-3">{item.max_marks}</td>
                            <td className="py-3">
                              <button
                                type="button"
                                onClick={() => {
                                  const next = rubricScores.filter((_, itemIndex) => itemIndex !== index);
                                  setRubricScores(next);
                                  setAwardedMarks(next.reduce((sum, row) => sum + row.awarded_marks, 0).toFixed(2));
                                }}
                                className="text-xs text-red-300 hover:text-red-200"
                              >
                                Remove
                              </button>
                            </td>
                          </tr>
                        ))}
                      </tbody>
                      <tfoot>
                        <tr className="font-semibold">
                          <td className="py-3">Total</td>
                          <td className="py-3">{rubricScores.reduce((sum, item) => sum + item.awarded_marks, 0)}</td>
                          <td className="py-3">{rubricScores.reduce((sum, item) => sum + item.max_marks, 0)} / {selectedAnswer.marks}</td>
                          <td />
                        </tr>
                      </tfoot>
                    </table>
                  </div>
                )}
              </div>

              <div>
                <label
                  htmlFor="examinerFeedback"
                  className="mb-2 block text-sm font-semibold"
                >
                  Examiner feedback for the student
                </label>
                <textarea
                  id="examinerFeedback"
                  rows={4}
                  maxLength={5000}
                  value={examinerFeedback}
                  onChange={(event) => setExaminerFeedback(event.target.value)}
                  placeholder="Write feedback explaining the awarded marks..."
                  className="w-full rounded-lg border border-slate-700 bg-slate-800 px-4 py-3 text-sm outline-none focus:border-blue-500"
                />
              </div>

              {selectedAnswer.question_type === "image_upload" && (
                <div className="rounded-xl border border-white/10 bg-slate-800/60 p-5">
                  <h3 className="font-semibold">Image answer annotations</h3>
                  <p className="mt-1 text-xs text-slate-400">
                    Add a comment or highlight marker using percentage coordinates on the submitted answer image.
                  </p>
                  <div className="mt-4 grid gap-3 sm:grid-cols-2">
                    <label className="text-sm">
                      Annotation type
                      <select
                        value={annotationType}
                        onChange={(event) => setAnnotationType(event.target.value as "highlight" | "comment")}
                        className="mt-2 w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-2"
                      >
                        <option value="comment">Text comment</option>
                        <option value="highlight">Highlight area</option>
                      </select>
                    </label>
                    <label className="text-sm">
                      X position (%)
                      <input type="number" min="0" max="100" value={annotationX} onChange={(event) => setAnnotationX(event.target.value)} className="mt-2 w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-2" />
                    </label>
                    <label className="text-sm">
                      Y position (%)
                      <input type="number" min="0" max="100" value={annotationY} onChange={(event) => setAnnotationY(event.target.value)} className="mt-2 w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-2" />
                    </label>
                    {annotationType === "highlight" && (
                      <>
                        <label className="text-sm">
                          Width (%)
                          <input type="number" min="0" max="100" value={annotationWidth} onChange={(event) => setAnnotationWidth(event.target.value)} className="mt-2 w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-2" />
                        </label>
                        <label className="text-sm">
                          Height (%)
                          <input type="number" min="0" max="100" value={annotationHeight} onChange={(event) => setAnnotationHeight(event.target.value)} className="mt-2 w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-2" />
                        </label>
                      </>
                    )}
                  </div>
                  <label className="mt-3 block text-sm">
                    Annotation text
                    <input
                      type="text"
                      maxLength={500}
                      value={annotationText}
                      onChange={(event) => setAnnotationText(event.target.value)}
                      placeholder="Explain this highlight or comment"
                      className="mt-2 w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-2"
                    />
                  </label>
                  <button
                    type="button"
                    onClick={() => {
                      const x = Number(annotationX);
                      const y = Number(annotationY);
                      const width = annotationType === "highlight" ? Number(annotationWidth) : 0;
                      const height = annotationType === "highlight" ? Number(annotationHeight) : 0;
                      if (
                        !annotationText.trim() ||
                        !Number.isFinite(x) || !Number.isFinite(y) ||
                        x < 0 || x > 100 || y < 0 || y > 100 ||
                        width < 0 || width > 100 || height < 0 || height > 100
                      ) {
                        setError("Enter valid annotation text and coordinates from 0 to 100.");
                        return;
                      }
                      setImageAnnotations((current) => [
                        ...current,
                        {
                          annotation_type: annotationType,
                          x,
                          y,
                          width,
                          height,
                          text: annotationText.trim(),
                        },
                      ]);
                      setAnnotationText("");
                      setError("");
                    }}
                    className="mt-4 rounded-lg border border-blue-400/30 px-4 py-2 text-sm font-semibold text-blue-300 hover:bg-blue-500/10"
                  >
                    Add annotation
                  </button>
                  {imageAnnotations.length > 0 && (
                    <ul className="mt-4 space-y-2">
                      {imageAnnotations.map((annotation, index) => (
                        <li key={index} className="flex flex-wrap items-center justify-between gap-3 rounded-lg bg-slate-900 p-3 text-sm">
                          <span className="text-slate-300">
                            <strong className="capitalize">{annotation.annotation_type}</strong>
                            {" · "}({annotation.x}%, {annotation.y}%): {annotation.text}
                          </span>
                          <button
                            type="button"
                            onClick={() => setImageAnnotations((current) => current.filter((_, itemIndex) => itemIndex !== index))}
                            className="text-xs text-red-300 hover:text-red-200"
                          >
                            Remove
                          </button>
                        </li>
                      ))}
                    </ul>
                  )}
                </div>
              )}

              <button
                type="button"
                onClick={saveFinalMarks}
                disabled={saving || (markRevisionInfo?.revisions_remaining ?? 3) <= 0}
                className="rounded-lg bg-green-600 px-6 py-3 font-semibold transition hover:bg-green-500 disabled:opacity-50"
              >
                {saving ? "Saving Marks..." : (markRevisionInfo?.revisions_remaining ?? 3) <= 0 ? "Revision limit reached" : "Save Final Marks"}
              </button>
            </div>
          </section>
        )}
      </div>
    </main>
  );
}
