"use client";
import { formatISTDateTime } from "@/lib/utils";

import { useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";

const API_URL =
  process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

type StudentBlockDetails = { blocked: boolean; status?: string; permanently_blocked?: boolean; unblock_grants_used?: number; maximum_unblock_grants?: number; exam_title?: string; activity_type?: string; reason?: string; event_details?: { count?: number; limit?: number; event_description?: string; block_number?: number; permanently_blocked?: boolean }; creator?: { name?: string; email?: string | null } };

interface Exam {
  id: number;
  title: string;
  subject?: string | null;
  duration_minutes: number;
  total_questions: number;
  start_time?: string | null;
  end_time?: string | null;
  negative_marking?: boolean;
  proctoring_enabled?: boolean;
  created_by_name?: string | null;
  created_by_role?: string | null;
  assigned_by_name?: string | null;
  assigned_by_role?: string | null;
}

function formatDate(value?: string | null) {
  if (!value) return "Not scheduled";

  const date = new Date(value);

  if (Number.isNaN(date.getTime())) return "Invalid date";

  return formatISTDateTime(value);
}

function getExamStatus(exam: Exam) {
  const now = Date.now();

  const start = exam.start_time
    ? new Date(exam.start_time).getTime()
    : null;

  const end = exam.end_time
    ? new Date(exam.end_time).getTime()
    : null;

  if (
    start !== null &&
    !Number.isNaN(start) &&
    now < start
  ) {
    return "Upcoming";
  }

  if (
    end !== null &&
    !Number.isNaN(end) &&
    now >= end
  ) {
    return "Ended";
  }

  if (
    start !== null &&
    end !== null &&
    !Number.isNaN(start) &&
    !Number.isNaN(end)
  ) {
    return "Available";
  }

  return "Schedule unavailable";
}

export default function StudentExamsPage() {
  const router = useRouter();

  const [exams, setExams] = useState<Exam[]>([]);
  const [searchTerm, setSearchTerm] = useState("");
  const [sortBy, setSortBy] = useState("start-asc");
  const [loading, setLoading] = useState(true);
  const [startingExamId, setStartingExamId] = useState<number | null>(null);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [blockDetails, setBlockDetails] = useState<StudentBlockDetails | null>(null);
  const [blockedExams, setBlockedExams] = useState<Record<number, StudentBlockDetails>>({});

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

  const loadExams = useCallback(async () => {
    setLoading(true);
    setError("");

    try {
      const headers = getHeaders();
      if (!headers) return;

      const response = await fetch(`${API_URL}/exams`, {
        method: "GET",
        headers,
      });

      if (response.status === 401 || response.status === 403) {
        router.replace("/login");
        return;
      }

      if (!response.ok) {
        throw new Error("Unable to load available examinations.");
      }

      const data = await response.json();

      const examList = Array.isArray(data)
        ? data
        : Array.isArray(data.exams)
          ? data.exams
          : null;

      if (!examList) {
        throw new Error("Unexpected examination data returned by the server.");
      }

      setExams(examList);
      const blockParams = new URLSearchParams();
      examList.forEach((exam: Exam) => blockParams.append("exam_ids", String(exam.id)));
      const blockResponse = await fetch(
        API_URL + "/unblock-requests/student?" + blockParams.toString(),
        { headers, cache: "no-store" },
      );
      if (blockResponse.ok) {
        const blockData = await blockResponse.json().catch(() => ({}));
        const statuses = blockData.statuses && typeof blockData.statuses === "object" ? blockData.statuses : {};
        setBlockedExams(Object.fromEntries(
          Object.entries(statuses).filter(([, value]) => Boolean((value as StudentBlockDetails).blocked))
            .map(([id, value]) => [Number(id), value as StudentBlockDetails]),
        ));
      } else {
        setBlockedExams({});
      }
    } catch (err) {
      setError(
        err instanceof Error
          ? err.message
          : "Unable to load examinations."
      );
    } finally {
      setLoading(false);
    }
  }, [getHeaders, router]);

  useEffect(() => {
    loadExams();
  }, [loadExams]);

  async function startExam(exam: Exam) {
    setError("");
    setMessage("");

    setStartingExamId(exam.id);

    try {
      const headers = getHeaders();
      if (!headers) return;

      const blockResponse = await fetch(API_URL + "/unblock-requests/student/" + exam.id, {
        headers,
        cache: "no-store",
      });
      const blockData = await blockResponse.json().catch(() => ({}));
      if (blockResponse.ok && blockData.blocked) {
        setBlockDetails(blockData);
        return;
      }
      if (getExamStatus(exam) !== "Available") {
        setError("This examination is not currently available.");
        return;
      }

      const response = await fetch(
        `${API_URL}/exam-sessions/start/${exam.id}`,
        {
          method: "POST",
          headers,
          body: undefined,
        }
      );

      const data = await response.json().catch(() => ({}));

      if (response.status === 403 && data.detail?.code === "EXAM_ACCESS_BLOCKED") {
        setBlockDetails({
          blocked: true,
          exam_title: data.detail.exam_title,
          activity_type: data.detail.activity_type,
          reason: data.detail.reason,
          creator: { name: data.detail.creator_name, email: data.detail.creator_email },
        });
        return;
      }
      if (response.status === 401 || response.status === 403) {
        router.replace("/login");
        return;
      }

      if (!response.ok) {
        throw new Error(
          typeof data.detail === "string" ? data.detail : "Unable to start this examination."
        );
      }

      const sessionId = data.session_id ?? data.id;

      const examToken =
        data.access_token ??
        data.exam_token ??
        data.exam_access_token ??
        data.token;
      const examRefreshToken = data.refresh_token;

      if (!sessionId || !examToken || !examRefreshToken) {
        throw new Error(
          "The server did not return the examination session ID and secure exam token."
        );
      }

      // Keep the examination token in this browser tab only.
      sessionStorage.setItem(
        `examguard_exam_token_${sessionId}`,
        examToken
      );
      sessionStorage.setItem(
        `examguard_exam_refresh_${sessionId}`,
        examRefreshToken
      );

      sessionStorage.setItem(
        "examguard_active_exam_session",
        String(sessionId)
      );
      sessionStorage.setItem(
        `examguard_exam_id_${sessionId}`,
        String(data.exam_id ?? exam.id)
      );

      router.push(`/student/exam/${sessionId}`);
    } catch (err) {
      setError(
        err instanceof Error
          ? err.message
          : "Unable to start examination."
      );
    } finally {
      setStartingExamId(null);
    }
  }

  const visibleExams = useMemo(() => [...exams]
    .filter((exam) => !searchTerm.trim() || [
      exam.title, exam.subject, exam.created_by_name, exam.assigned_by_name,
    ].some((value) => String(value || "").toLowerCase().includes(searchTerm.trim().toLowerCase())))
    .sort((a, b) => {
      if (sortBy === "name") return a.title.localeCompare(b.title);
      if (sortBy === "duration") return a.duration_minutes - b.duration_minutes;
      if (sortBy === "questions") return a.total_questions - b.total_questions;
      if (sortBy === "start-desc") return (b.start_time || "").localeCompare(a.start_time || "");
      return (a.start_time || "").localeCompare(b.start_time || "");
    }), [exams, searchTerm, sortBy]);

  return (
    <main className="eg-workspace eg-student-workspace min-h-screen text-white">
      <header className="border-b border-white/10 bg-slate-900">
        <div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-4 px-6 py-5">
          <div>
            <Link
              href="/student/dashboard"
              className="text-2xl font-bold"
            >
              ExamGuard <span className="text-blue-400">AI</span>
            </Link>

            <p className="mt-1 text-sm text-slate-400">
              Student / Examinations
            </p>
          </div>

          <Link
            href="/student/dashboard"
            className="rounded-lg border border-white/20 px-4 py-2 text-sm transition hover:bg-white/10"
          >
            ← Dashboard
          </Link>
        </div>
      </header>

      {blockDetails?.blocked && (
        <div role="alertdialog" aria-modal="true" className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/90 p-4">
          <section className="w-full max-w-lg rounded-2xl border border-red-400/40 bg-slate-900 p-6">
            <p className="text-sm font-bold uppercase text-red-300">{blockDetails.status === "permanently_blocked" || blockDetails.permanently_blocked ? "Permanent examination block" : "Examination access blocked"}</p>
            <h2 className="mt-2 text-2xl font-bold">{blockDetails.exam_title || "Examination"}</h2>
            <p className="mt-4 text-sm text-slate-200">Blocked due to: <strong>{(blockDetails.activity_type || "").replaceAll("_", " ")}</strong></p>\n            <p className="mt-2 text-sm text-slate-300">Successful unblocks used: <strong>{blockDetails.unblock_grants_used ?? 0} / {blockDetails.maximum_unblock_grants ?? 3}</strong></p>\n            {(blockDetails.status === "permanently_blocked" || blockDetails.permanently_blocked) && <p className="mt-3 rounded-xl border border-red-400/40 bg-red-500/10 p-4 text-sm font-bold text-red-200">You are permanently blocked from this examination. Three examiner unblocks have already been used. You cannot resume this examination.</p>}
            <p className="mt-2 rounded-xl bg-slate-800 p-4 text-sm text-slate-300">{blockDetails.reason}</p>
            {blockDetails.event_details && <div className="mt-3 rounded-xl border border-amber-400/20 bg-amber-400/5 p-3 text-sm text-amber-100">
              <p>Recorded count: {blockDetails.event_details.count ?? "—"} / {blockDetails.event_details.limit ?? "—"}</p>
              {blockDetails.event_details.event_description && <p className="mt-1 text-slate-300">Latest event details: {blockDetails.event_details.event_description}</p>}
            </div>}
            <div className="mt-4 rounded-xl border border-white/10 p-4 text-sm">
              <p className="font-semibold">{blockDetails.status === "permanently_blocked" || blockDetails.permanently_blocked ? "Examination access is permanently closed" : "Contact the examination creator to request unblocking"}</p>
              <p className="mt-1 text-slate-300">{blockDetails.status === "permanently_blocked" || blockDetails.permanently_blocked ? "No further unblock is available." : (blockDetails.creator?.name || "Examination creator")}</p>
              {blockDetails.status !== "permanently_blocked" && !blockDetails.permanently_blocked && blockDetails.creator?.email && <a className="mt-1 inline-block text-cyan-300 underline" href={"mailto:" + blockDetails.creator.email}>{blockDetails.creator.email}</a>}
            </div>
            <button onClick={() => router.push("/student/dashboard")} className="mt-5 rounded-lg bg-slate-700 px-5 py-2 text-sm font-semibold hover:bg-slate-600">Return to homepage</button>
          </section>
        </div>
      )}
      <div className="mx-auto max-w-7xl px-6 py-10">
        <div className="flex flex-wrap items-center justify-between gap-4">
          <div>
            <h1 className="text-3xl font-bold">
              Available Examinations
            </h1>

            <p className="mt-2 text-slate-400">
              Check your examination schedule and start an eligible exam.
            </p>
          </div>

          <div className="flex flex-wrap gap-3">
            <input type="search" value={searchTerm} onChange={(event) => setSearchTerm(event.target.value)} placeholder="Search examination, subject, creator, or assigner" aria-label="Search examinations" className="rounded-lg border border-white/15 bg-slate-800 px-3 py-2 text-sm text-white" />
            <select value={sortBy} onChange={(event) => setSortBy(event.target.value)} aria-label="Sort examinations" className="rounded-lg border border-white/15 bg-slate-800 px-3 py-2 text-sm text-white">
              <option value="start-asc">Earliest start</option><option value="start-desc">Latest start</option><option value="name">Name A to Z</option><option value="duration">Shortest duration</option><option value="questions">Fewest questions</option>
            </select>
                      <button
            type="button"
            onClick={loadExams}
            disabled={loading}
            className="rounded-lg border border-white/20 px-4 py-2 text-sm transition hover:bg-white/10 disabled:opacity-50"
          >
            Refresh
          </button>
          </div>
        </div>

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

        {loading ? (
          <p className="py-16 text-center text-slate-400">
            Loading examinations...
          </p>
        ) : visibleExams.length === 0 ? (
          <section className="mt-8 rounded-2xl border border-white/10 bg-slate-900 p-10 text-center">
            <h2 className="text-xl font-semibold">
              No examinations found
            </h2>

            <p className="mt-2 text-sm text-slate-400">
              {exams.length === 0 ? "There are currently no examinations available to display." : "No examinations match your search."}
            </p>
          </section>
        ) : (
          <section className="mt-8 grid gap-6 md:grid-cols-2">
            {visibleExams.map((exam) => {
              const status = getExamStatus(exam);
              const isStarting = startingExamId === exam.id;

              return (
                <article
                  key={exam.id}
                  className="rounded-2xl border border-white/10 bg-slate-900 p-6"
                >
                  <div className="flex flex-wrap items-start justify-between gap-3">
                    <div>
                      <h2 className="text-xl font-bold">
                        {exam.title}
                      </h2>

                      <p className="mt-1 text-sm text-slate-400">
                        {exam.subject || "Subject not specified"}
                      </p>
                    </div>

                    <span
                      className={`rounded-full px-3 py-1 text-xs ${
                        status === "Available"
                          ? "bg-green-500/10 text-green-300"
                          : status === "Upcoming"
                            ? "bg-blue-500/10 text-blue-300"
                            : status === "Ended"
                              ? "bg-slate-700 text-slate-400"
                              : "bg-amber-500/10 text-amber-300"
                      }`}
                    >
                      {status}
                    </span>
                  </div>

                  {blockedExams[exam.id] && <p className="mb-3 rounded-lg border border-red-400/30 bg-red-400/10 px-3 py-2 text-xs font-semibold text-red-200">{blockedExams[exam.id].status === "permanently_blocked" || blockedExams[exam.id].permanently_blocked ? "PERMANENTLY BLOCKED — no further access to this examination" : `Access blocked: ${(blockedExams[exam.id].activity_type || "").replaceAll("_", " ")}`} {blockedExams[exam.id].unblock_grants_used !== undefined && `(Unblocks: ${blockedExams[exam.id].unblock_grants_used}/3)`}</p>}
                  <div className="mt-6 space-y-3 text-sm text-slate-300">
                    <div className="flex justify-between gap-4">
                      <span className="text-slate-400">Created by</span>
                      <span className="text-right">
                        {exam.created_by_name || "Not available"}
                        {exam.created_by_role ? ` (${exam.created_by_role === "admin" ? "Admin" : "Examiner"})` : ""}
                      </span>
                    </div>
                    <div className="flex justify-between gap-4">
                      <span className="text-slate-400">Assigned by</span>
                      <span className="text-right">
                        {exam.assigned_by_name || "Not available"}
                        {exam.assigned_by_role ? ` (${exam.assigned_by_role === "admin" ? "Admin" : "Examiner"})` : ""}
                      </span>
                    </div>

                    <div className="flex justify-between gap-4">
                      <span className="text-slate-400">Duration</span>
                      <span>{exam.duration_minutes} minutes</span>
                    </div>

                    <div className="flex justify-between gap-4">
                      <span className="text-slate-400">Questions</span>
                      <span>{exam.total_questions}</span>
                    </div>

                    <div className="flex justify-between gap-4">
                      <span className="text-slate-400">Starts</span>
                      <span className="text-right">
                        {formatDate(exam.start_time)}
                      </span>
                    </div>

                    <div className="flex justify-between gap-4">
                      <span className="text-slate-400">Ends</span>
                      <span className="text-right">
                        {formatDate(exam.end_time)}
                      </span>
                    </div>

                    <div className="flex justify-between gap-4">
                      <span className="text-slate-400">
                        Negative marking
                      </span>
                      <span>
                        {exam.negative_marking ? "Enabled" : "Disabled"}
                      </span>
                    </div>

                    <div className="flex justify-between gap-4">
                      <span className="text-slate-400">
                        AI proctoring
                      </span>
                      <span>
                        {exam.proctoring_enabled ? "Enabled" : "Disabled"}
                      </span>
                    </div>
                  </div>

                  <button
                    type="button"
                    onClick={() => startExam(exam)}
                    disabled={(!blockedExams[exam.id] && status !== "Available") || startingExamId !== null}
                    className="mt-7 w-full rounded-lg bg-blue-600 px-5 py-3 font-semibold transition hover:bg-blue-500 disabled:cursor-not-allowed disabled:bg-slate-700 disabled:text-slate-400"
                  >
                    {blockedExams[exam.id]
                      ? "View Block Details"
                      : isStarting
                      ? "Starting Examination..."
                      : status === "Available"
                        ? "Start Examination"
                        : status === "Upcoming"
                          ? "Not Started Yet"
                          : status === "Ended"
                            ? "Examination Ended"
                            : "Unavailable"}
                  </button>
                </article>
              );
            })}
          </section>
        )}
      </div>
    </main>
  );
}
