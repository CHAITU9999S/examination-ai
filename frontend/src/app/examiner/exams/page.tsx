
"use client";

import { FormEvent, useCallback, useEffect, useState } from "react";
import Link from "next/link";
import AdminSectionNavigation from "../../admin/components/AdminSectionNavigation";
import { useRouter } from "next/navigation";

const API_URL =
  process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

const difficultyLevels = ["easy", "medium", "hard"] as const;
const questionTypes = ["MCQ", "multi_select", "short_answer", "long_answer", "image_upload"] as const;
const defaultGroupCounts: Record<string, string> = Object.fromEntries(
  difficultyLevels.flatMap((difficulty) =>
    questionTypes.map((type) => [`${difficulty}|${type}`, "0"])
  )
);
const defaultQuestionTimeLimits: Record<string, string> = Object.fromEntries(
  difficultyLevels.flatMap((difficulty) =>
    questionTypes.map((type) => [`${difficulty}|${type}`, ""])
  )
);
const defaultGroupMarks: Record<string, string> = Object.fromEntries(
  difficultyLevels.flatMap((difficulty) =>
    questionTypes.map((type) => [`${difficulty}|${type}`, ""])
  )
);
const suspiciousActivityTypes = [
  ["face_not_detected", "Face not detected"],
  ["multiple_faces", "Multiple faces detected"],
  ["gaze_away", "Gaze away from screen"],
  ["suspicious_movement", "Suspicious head movement"],
  ["tab_switch", "Tab switching"],
  ["window_blur", "Window focus lost"],
  ["webcam_error", "Webcam issues"],
  ["fullscreen_exit", "Fullscreen exited"],
  ["context_menu_attempt", "Right-click / context menu attempts"],
  ["copy_attempt", "Copy attempts"],
  ["cut_attempt", "Cut attempts"],
  ["paste_attempt", "Paste attempts"],
  ["text_selection_attempt", "Text selection attempts"],
] as const;
const defaultSuspiciousLimits: Record<string, string> = Object.fromEntries(
  suspiciousActivityTypes.map(([key]) => [key, "3"])
);

function istDateTimeToIso(value: string) {
  const withSeconds = value.length === 16 ? `${value}:00` : value;
  const date = new Date(`${withSeconds}+05:30`);
  if (Number.isNaN(date.getTime())) throw new Error("Enter a valid IST schedule time.");
  return date.toISOString();
}

export default function ExaminerExamsPage() {
  const router = useRouter();

  const [staffRole, setStaffRole] = useState<"admin" | "examiner">("examiner");
  const [creating, setCreating] = useState(false);

  const [title, setTitle] = useState("");
  const [subject, setSubject] = useState("");
  const [duration, setDuration] = useState("60");
  const [useOverallTimer, setUseOverallTimer] = useState(true);
  const [useQuestionTimers, setUseQuestionTimers] = useState(false);
  const [totalQuestions, setTotalQuestions] = useState("20");
  const [questionTimeLimits, setQuestionTimeLimits] = useState<Record<string, string>>(defaultQuestionTimeLimits);
  const [totalMarks, setTotalMarks] = useState("");
  const [marksMode, setMarksMode] = useState<"total" | "question_groups" | "question_bank">("question_groups");
  const [groupMarks, setGroupMarks] = useState<Record<string, string>>(defaultGroupMarks);
  const [startTime, setStartTime] = useState("");
  const [endTime, setEndTime] = useState("");
  const [negativeMarking, setNegativeMarking] = useState(false);
  const [proctoringEnabled, setProctoringEnabled] = useState(true);
  const [gazeSensitivity, setGazeSensitivity] = useState("0.5");
  const [maxTabWarnings, setMaxTabWarnings] = useState("3");
  const [suspiciousLimits, setSuspiciousLimits] = useState<Record<string, string>>(defaultSuspiciousLimits);
  const [randomizeQuestions, setRandomizeQuestions] = useState(true);
  const [mandatoryQuestionsEnabled, setMandatoryQuestionsEnabled] = useState(false);
  const [mandatoryQuestionCount, setMandatoryQuestionCount] = useState("");
  const [mandatoryQuestionType, setMandatoryQuestionType] = useState("");
  const [mandatoryQuestionDifficulty, setMandatoryQuestionDifficulty] = useState("");
  const [mandatoryQuestionMarks, setMandatoryQuestionMarks] = useState("");
  const [useGroupCounts, setUseGroupCounts] = useState(false);
  const [groupCounts, setGroupCounts] = useState<Record<string, string>>(defaultGroupCounts);

  const [error, setError] = useState("");
  const [message, setMessage] = useState("");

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

  const loadProfile = useCallback(async () => {
    setError("");

    try {
      const headers = getHeaders();
      if (!headers) return;

      const profileResponse = await fetch(`${API_URL}/users/me`, {
        method: "GET",
        headers,
        cache: "no-store",
      });
      if (!profileResponse.ok) throw new Error("Unable to load your staff account.");
      const profile = await profileResponse.json();
      if (profile.role !== "admin" && profile.role !== "examiner") {
        router.replace("/login");
        return;
      }
      setStaffRole(profile.role);

    } catch (err) {
      setError(
        err instanceof Error
          ? err.message
          : "Unable to load examinations."
      );
    }
  }, [getHeaders, router]);

  useEffect(() => {
    loadProfile();
  }, [loadProfile]);

  function resetForm() {
    setTitle("");
    setSubject("");
    setDuration("60");
    setUseOverallTimer(true);
    setUseQuestionTimers(false);
    setTotalQuestions("20");
    setQuestionTimeLimits(defaultQuestionTimeLimits);
    setTotalMarks("");
    setMarksMode("question_groups");
    setGroupMarks(defaultGroupMarks);
    setStartTime("");
    setEndTime("");
    setNegativeMarking(false);
    setProctoringEnabled(true);
    setGazeSensitivity("0.5");
    setMaxTabWarnings("3");
    setSuspiciousLimits(defaultSuspiciousLimits);
    setRandomizeQuestions(true);
    setMandatoryQuestionsEnabled(false);
    setMandatoryQuestionCount("");
    setMandatoryQuestionType("");
    setMandatoryQuestionDifficulty("");
    setMandatoryQuestionMarks("");
    setUseGroupCounts(false);
    setGroupCounts(defaultGroupCounts);
  }

  async function createExam(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();

    setError("");
    setMessage("");

    const durationValue = useOverallTimer && duration.trim() ? Number(duration) : null;
    const totalMarksValue = (marksMode === "total" || marksMode === "question_bank") && totalMarks.trim() ? Number(totalMarks) : null;
    const parsedGroupMarks = Object.fromEntries(
      Object.entries(groupMarks).filter(([, value]) => value.trim() !== "").map(([key, value]) => [key, Number(value)])
    ) as Record<string, number>;
    const parsedGroupCounts = Object.fromEntries(
      Object.entries(groupCounts).map(([key, value]) => [key, Number(value || 0)])
    ) as Record<string, number>;
    const configuredGroupTotal = Object.values(parsedGroupCounts).reduce((sum, value) => sum + value, 0);
    const questionCount = useGroupCounts ? configuredGroupTotal : Number(totalQuestions);
    const parsedQuestionTimes = useQuestionTimers ? Object.fromEntries(
      Object.entries(questionTimeLimits)
        .filter(([, value]) => value.trim() !== "")
        .map(([key, value]) => [key, Number(value)])
    ) as Record<string, number> : {};
    const sensitivity = Number(gazeSensitivity);
    const tabWarnings = Number(maxTabWarnings);
    const parsedSuspiciousLimits = Object.fromEntries(
      Object.entries(suspiciousLimits).map(([key, value]) => [key, Number(value || 0)])
    ) as Record<string, number>;
    if (Object.values(parsedSuspiciousLimits).some((value) => !Number.isInteger(value) || value < 0 || value > 100)) {
      setError("Each suspicious-activity limit must be a whole number from 0 to 100. Use 0 to disable automatic blocking for that activity.");
      return;
    }

    if (!title.trim() || !subject.trim()) {
      setError("Enter the examination title and subject.");
      return;
    }

    if (
      durationValue !== null &&
      (!Number.isInteger(durationValue) || durationValue <= 0)
    ) {
      setError("Overall examination time must be a positive whole number of minutes.");
      return;
    }

    if (
      !Number.isInteger(questionCount) || questionCount <= 0
    ) {
      setError(useGroupCounts ? "Configure at least one question in the type/difficulty groups." : "Question count must be a positive whole number.");
      return;
    }

    if ((marksMode === "total" || marksMode === "question_bank") && (totalMarksValue === null || !Number.isFinite(totalMarksValue) || totalMarksValue <= 0)) {
      setError("Enter a positive Total Marks value.");
      return;
    }
    if (marksMode === "question_groups") {
      if (!Object.keys(parsedGroupMarks).length || Object.values(parsedGroupMarks).some((value) => !Number.isFinite(value) || value <= 0)) {
        setError("Enter positive marks for the question type/difficulty groups used by this examination.");
        return;
      }
      if (useGroupCounts) {
        const unmarkedGroups = Object.entries(parsedGroupCounts).filter(([key, count]) => count > 0 && parsedGroupMarks[key] === undefined).map(([key]) => key.replace("|", " / "));
        if (unmarkedGroups.length) {
          setError(`Enter marks for every selected question group: ${unmarkedGroups.join(", ")}.`);
          return;
        }
      }
    }

    if (Object.values(parsedQuestionTimes).some((value) => !Number.isInteger(value) || value < 1 || value > 7200)) {
      setError("Each question-group time must be a whole number of seconds between 1 and 7200.");
      return;
    }

    if (!useOverallTimer && !useQuestionTimers) {
      setError("Select an overall examination timer, question timers, or both.");
      return;
    }
    if (useOverallTimer && durationValue === null) {
      setError("Enter the overall examination time.");
      return;
    }
    if (useQuestionTimers && Object.keys(parsedQuestionTimes).length === 0) {
      setError("Enter at least one question-group time limit.");
      return;
    }

    if (useQuestionTimers && useGroupCounts) {
      const untimedGroups = Object.entries(parsedGroupCounts)
        .filter(([key, count]) => count > 0 && parsedQuestionTimes[key] === undefined)
        .map(([key]) => key.replace("|", " / "));
      if (untimedGroups.length) {
        setError(`Add a question time limit for every selected group: ${untimedGroups.join(", ")}.`);
        return;
      }
    }

    if (Boolean(startTime) !== Boolean(endTime)) {
      setError("Enter both examination times, or leave both empty to schedule later.");
      return;
    }

    let startIso: string | null = null;
    let endIso: string | null = null;
    if (startTime && endTime) {
      try {
        startIso = istDateTimeToIso(startTime);
        endIso = istDateTimeToIso(endTime);
      } catch (error) {
        setError(error instanceof Error ? error.message : "Enter valid IST schedule times.");
        return;
      }
      const startDate = new Date(startIso);
      const endDate = new Date(endIso);

      if (
        Number.isNaN(startDate.getTime()) ||
        Number.isNaN(endDate.getTime()) ||
        endDate <= startDate
      ) {
        setError("The examination end time must be after its start time.");
        return;
      }
    }

    if (
      !Number.isFinite(sensitivity) ||
      sensitivity < 0 ||
      sensitivity > 1
    ) {
      setError("Gaze sensitivity must be between 0 and 1.");
      return;
    }

    if (
      !Number.isInteger(tabWarnings) ||
      tabWarnings < 0
    ) {
      setError("Maximum tab warnings must be a non-negative whole number.");
      return;
    }

    let selectionRules: Record<string, unknown> = { marks_mode: marksMode };
    if (useGroupCounts) {
      if (Object.values(parsedGroupCounts).some((value) => !Number.isInteger(value) || value < 0)) {
        setError("Every type/difficulty count must be a non-negative whole number.");
        return;
      }
      selectionRules.group_counts = parsedGroupCounts;
    }
    if (marksMode === "question_groups") selectionRules.marks_by_group = parsedGroupMarks;
    const mandatoryCount = mandatoryQuestionCount.trim() === "" ? null : Number(mandatoryQuestionCount);
    if (mandatoryQuestionsEnabled && mandatoryCount !== null && (!Number.isInteger(mandatoryCount) || mandatoryCount < 1 || mandatoryCount > questionCount)) {
      setError("Enter a whole-number mandatory count between 1 and the total number of questions, or leave it blank for AI to decide.");
      return;
    }
    const mandatoryMarks = mandatoryQuestionMarks.trim() === "" ? null : Number(mandatoryQuestionMarks);
    if (mandatoryQuestionsEnabled && mandatoryMarks !== null && (!Number.isFinite(mandatoryMarks) || mandatoryMarks <= 0)) {
      setError("Mandatory question marks must be a positive number, or leave them blank for AI to decide.");
      return;
    }
    selectionRules.mandatory_questions_enabled = mandatoryQuestionsEnabled;
    if (mandatoryQuestionsEnabled) {
      if (mandatoryCount !== null) selectionRules.mandatory_question_count = mandatoryCount;
      if (mandatoryQuestionType) selectionRules.mandatory_question_type = mandatoryQuestionType;
      if (mandatoryQuestionDifficulty) selectionRules.mandatory_question_difficulty = mandatoryQuestionDifficulty;
      if (mandatoryMarks !== null) selectionRules.mandatory_question_marks = mandatoryMarks;
    } else {
      delete selectionRules.mandatory_question_count;
      delete selectionRules.mandatory_question_type;
      delete selectionRules.mandatory_question_difficulty;
      delete selectionRules.mandatory_question_marks;
    }
    if (useQuestionTimers && Object.keys(parsedQuestionTimes).length) {
      selectionRules.question_time_limits = parsedQuestionTimes;
    }

    setCreating(true);

    try {
      const headers = getHeaders();
      if (!headers) return;

      const payload = {
        title: title.trim(),
        subject: subject.trim(),
        duration_minutes: useOverallTimer ? durationValue : null,
        total_questions: questionCount,
        total_marks: totalMarksValue,
        start_time: startIso,
        end_time: endIso,
        randomize_questions: randomizeQuestions,
        selection_rules: selectionRules,
        negative_marking: negativeMarking,
        proctoring_enabled: proctoringEnabled,
        gaze_tracking_sensitivity: sensitivity,
        max_tab_switch_warnings: parsedSuspiciousLimits.tab_switch ?? tabWarnings,
        suspicious_activity_limits: parsedSuspiciousLimits,
      };

      const response = await fetch(`${API_URL}/exams`, {
        method: "POST",
        headers,
        body: JSON.stringify(payload),
      });

      const data = await response.json().catch(() => ({}));

      if (!response.ok) {
        throw new Error(
          data.detail || "Unable to create examination."
        );
      }

      setMessage("Examination created successfully.");
      resetForm();
      if (data.exam_id) {
        router.push(`/examiner/exams/${data.exam_id}/question-sources`);
      }
    } catch (err) {
      setError(
        err instanceof Error
          ? err.message
          : "Unable to create examination."
      );
    } finally {
      setCreating(false);
    }
  }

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
              {staffRole === "admin" ? "Administrator" : "Examiner"} / Examination Management
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <AdminSectionNavigation
              previousHref={staffRole === "admin" ? "/admin/sections/examinations" : "/examiner/dashboard"}
              previousLabel="Previous Section"
              dashboardHref={staffRole === "admin" ? "/admin/dashboard" : "/examiner/dashboard"}
            />
            <Link href={staffRole === "admin" ? "/admin/exams" : "/staff/examinations"} className="rounded-lg border border-white/20 px-4 py-2 text-sm transition hover:bg-white/10">Examinations</Link>
            <Link href="/staff/manage-exams" className="rounded-lg border border-cyan-500/40 px-4 py-2 text-sm text-cyan-300 hover:bg-cyan-500/10">Manage Examination</Link>
            <Link href="/staff/unblock-exams" className="rounded-lg border border-amber-400/40 px-4 py-2 text-sm text-amber-200 hover:bg-amber-400/10">Unblock Examination</Link>
            <Link href="/staff/question-banks" className="rounded-lg border border-white/20 px-4 py-2 text-sm">Question Banks</Link>
            <Link href="/examiner/question-banks" className="rounded-lg border border-cyan-500/40 px-4 py-2 text-sm text-cyan-300">Manage Question Bank</Link>
          </div>
        </div>
      </header>

      <div className="mx-auto max-w-7xl px-6 py-10">
        <h1 className="text-3xl font-bold">
          Create Examination
        </h1>

        <p className="mt-2 text-slate-400">
          Create and configure your online examinations.
        </p>

        <div className="mt-5">
          <Link href="/examiner/question-banks" className="inline-flex rounded-lg border border-cyan-500/40 px-4 py-2 text-sm font-semibold text-cyan-300 hover:bg-cyan-500/10">
            Manage My Question Banks
          </Link>
        </div>

        {message && (
          <div role="status" className="mt-6 rounded-xl border border-green-500/30 bg-green-500/10 px-5 py-4 text-sm text-green-300">
            {message}
          </div>
        )}

        {error && (
          <div
            role="alert"
            className="mt-6 rounded-xl border border-red-500/30 bg-red-500/10 px-5 py-4 text-sm text-red-300"
          >
            {error}
          </div>
        )}

        <section className="mt-8 rounded-2xl border border-white/10 bg-slate-900 p-6">
          <h2 className="text-xl font-bold">Create Examination</h2>

          <form onSubmit={createExam} className="mt-6 space-y-6">
            <div className="grid gap-5 sm:grid-cols-2">
              <div>
                <label htmlFor="title" className="mb-2 block text-sm font-medium">
                  Examination title
                </label>

                <input
                  id="title"
                  required
                  maxLength={200}
                  value={title}
                  onChange={(event) => setTitle(event.target.value)}
                  placeholder="Enter examination title"
                  className="w-full rounded-lg border border-slate-700 bg-slate-800 px-4 py-3 outline-none focus:border-blue-500"
                />
              </div>

              <div>
                <label htmlFor="subject" className="mb-2 block text-sm font-medium">
                  Subject
                </label>

                <input
                  id="subject"
                  required
                  maxLength={100}
                  value={subject}
                  onChange={(event) => setSubject(event.target.value)}
                  placeholder="Enter subject"
                  className="w-full rounded-lg border border-slate-700 bg-slate-800 px-4 py-3 outline-none focus:border-blue-500"
                />
              </div>
            </div>
            <section className="rounded-xl border border-cyan-500/20 bg-cyan-500/5 p-4">
              <h3 className="font-semibold text-white">Mandatory Questions (Optional)</h3>
              <p className="mt-1 text-sm text-slate-400">Enable this to reserve the same mandatory questions for every student's paper. You may specify any combination of count, type, difficulty and marks, or leave a field blank for AI to decide. Manually selected mandatory Question Bank questions are preserved; AI fills only the remaining mandatory slots in PDF-only and combined examinations.</p>
              <label className="mt-3 flex items-center gap-3 text-sm text-slate-200">
                <input type="checkbox" checked={mandatoryQuestionsEnabled} onChange={(event) => setMandatoryQuestionsEnabled(event.target.checked)} className="h-4 w-4" />
                Enable mandatory questions
              </label>
              {mandatoryQuestionsEnabled && <div className="mt-4 grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
                <label className="text-sm text-slate-300">Number (blank = AI decides)
                  <input type="number" min="1" max={totalQuestions} step="1" value={mandatoryQuestionCount} onChange={(event) => setMandatoryQuestionCount(event.target.value)} placeholder="AI decides" className="mt-2 w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 text-white" />
                </label>
                <label className="text-sm text-slate-300">Question type
                  <select value={mandatoryQuestionType} onChange={(event) => setMandatoryQuestionType(event.target.value)} className="mt-2 w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 text-white">
                    <option value="">AI decides</option>
                    {questionTypes.map((type) => <option key={type} value={type}>{type}</option>)}
                  </select>
                </label>
                <label className="text-sm text-slate-300">Difficulty
                  <select value={mandatoryQuestionDifficulty} onChange={(event) => setMandatoryQuestionDifficulty(event.target.value)} className="mt-2 w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 text-white">
                    <option value="">AI decides</option>
                    {difficultyLevels.map((level) => <option key={level} value={level}>{level}</option>)}
                  </select>
                </label>
                <label className="text-sm text-slate-300">Marks per mandatory question
                  <input type="number" min="0.01" step="0.01" value={mandatoryQuestionMarks} onChange={(event) => setMandatoryQuestionMarks(event.target.value)} placeholder="AI decides" className="mt-2 w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 text-white" />
                </label>
              </div>}
            </section>
            <div className="grid items-start gap-5 xl:grid-cols-3">
              <section className="min-w-0 rounded-xl border border-white/10 bg-slate-800/60 p-5">
                <h3 className="font-semibold">Time Settings</h3>
                <div className="mt-4 space-y-4">
              <div className="grid gap-3 sm:grid-cols-2">
                <label className="flex items-center gap-3 text-sm"><input type="checkbox" checked={useOverallTimer} onChange={(event) => setUseOverallTimer(event.target.checked)} className="h-4 w-4" />Overall examination timer</label>
                <label className="flex items-center gap-3 text-sm"><input type="checkbox" checked={useQuestionTimers} onChange={(event) => setUseQuestionTimers(event.target.checked)} className="h-4 w-4" />Individual question timers by type and difficulty</label>
              </div>
              {useOverallTimer && <div>
                <label htmlFor="duration" className="mb-2 block text-sm font-medium">
                  Overall examination time (minutes)
                </label>
                <input
                  id="duration"
                  type="number"
                  min="1"
                  step="1"
                  value={duration}
                  onChange={(event) => setDuration(event.target.value)}
                  placeholder="Enter total examination time"
                  className="w-full rounded-lg border border-slate-700 bg-slate-800 px-4 py-3 outline-none focus:border-blue-500"
                />
              </div>}

              <div>
                <label htmlFor="startTime" className="mb-2 block text-sm font-medium">
                  Examination start (IST, optional)
                </label>

                <input
                  id="startTime"
                  type="datetime-local"
                  value={startTime}
                  onChange={(event) => setStartTime(event.target.value)}
                  className="w-full rounded-lg border border-slate-700 bg-slate-800 px-4 py-3 text-white outline-none focus:border-blue-500"
                />
              </div>

              <div>
                <label htmlFor="endTime" className="mb-2 block text-sm font-medium">
                  Examination end (IST, optional)
                </label>

                <input
                  id="endTime"
                  type="datetime-local"
                  value={endTime}
                  onChange={(event) => setEndTime(event.target.value)}
                  className="w-full rounded-lg border border-slate-700 bg-slate-800 px-4 py-3 text-white outline-none focus:border-blue-500"
                />
              </div>
            <p className="text-xs text-slate-400">You can leave both schedule times empty and schedule this examination later from its management page. Students cannot start an examination until it has been scheduled.</p>
                </div>
                {useQuestionTimers && <div className="mt-5 border-t border-white/10 pt-4">
            <div className="rounded-xl border border-white/10 bg-slate-800/60 p-5">
              <h3 className="font-semibold">Question Time Limits</h3>
              <p className="mt-2 text-xs text-slate-400">
                Set a separate time limit in seconds for each question type and difficulty group. Leave a group blank if it should not have an individual timer. When overall examination time is blank, every question selected for the paper must have a group timer.
              </p>
              <div className="mt-4 overflow-x-auto">
                <table className="w-full min-w-[720px] text-left text-xs">
                  <thead>
                    <tr className="border-b border-white/10 text-slate-400">
                      <th className="p-2">Difficulty</th>
                      {questionTypes.map((type) => <th key={type} className="p-2">{type}</th>)}
                    </tr>
                  </thead>
                  <tbody>
                    {difficultyLevels.map((level) => (
                      <tr key={level} className="border-b border-white/5">
                        <th className="p-2 capitalize text-slate-300">{level}</th>
                        {questionTypes.map((type) => {
                          const key = `${level}|${type}`;
                          return (
                            <td key={key} className="p-2">
                              <input
                                type="number"
                                min="1"
                                max="7200"
                                step="1"
                                value={questionTimeLimits[key] ?? ""}
                                onChange={(event) => setQuestionTimeLimits((current) => ({ ...current, [key]: event.target.value }))}
                                placeholder="Seconds"
                                className="w-24 rounded-lg border border-slate-700 bg-slate-900 px-2 py-2 text-white"
                                aria-label={`${level} ${type} time limit in seconds`}
                              />
                            </td>
                          );
                        })}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
                </div>}
              </section>
              <section className="min-w-0 rounded-xl border border-white/10 bg-slate-800/60 p-5">
                <h3 className="font-semibold">Marks Settings</h3>
              <div className="mt-4 grid gap-4 sm:grid-cols-2">
                <label className="flex items-center gap-3 text-sm"><input type="radio" name="marksMode" checked={marksMode === "total"} onChange={() => setMarksMode("total")} className="h-4 w-4" />Total marks for the complete examination</label>
                <label className="flex items-center gap-3 text-sm"><input type="radio" name="marksMode" checked={marksMode === "question_groups"} onChange={() => setMarksMode("question_groups")} className="h-4 w-4" />Marks per question by type and difficulty</label>
                <label className="flex items-center gap-3 text-sm sm:col-span-2"><input type="radio" name="marksMode" checked={marksMode === "question_bank"} onChange={() => setMarksMode("question_bank")} className="h-4 w-4" />Use marks assigned to individual questions in the question bank</label>
                {marksMode === "question_bank" && <p className="text-xs text-slate-400 sm:col-span-2">The original marks assigned to each selected question in its question bank will be used. Enter the exact Total Marks required for every student's paper; the system will select questions whose original marks add up to that total. Individual question marks cannot be edited in this mode.</p>}
                {(marksMode === "total" || marksMode === "question_bank") && <div>
                <label htmlFor="totalMarks" className="mb-2 block text-sm font-medium">
                  Total Marks
                </label>
                <input
                  id="totalMarks"
                  type="number"
                  min="0.01"
                  step="0.01"
                  value={totalMarks}
                  onChange={(event) => setTotalMarks(event.target.value)}
                  placeholder="Enter total marks for every student's paper"
                  className="w-full rounded-lg border border-slate-700 bg-slate-800 px-4 py-3 outline-none focus:border-blue-500"
                />
                <p className="mt-2 text-xs text-slate-400">{marksMode === "total" ? "Every student's generated paper must add up to this exact total while satisfying the configured question count and type/difficulty distribution. After adding questions, you can edit each question's marks in the examination question list." : "Every student's paper must add up to this exact total using the original question-bank marks. Question marks remain unchanged and cannot be edited in this mode."}</p>
                </div>}
                {marksMode === "question_groups" && <div className="sm:col-span-2">
                  <p className="mb-3 text-xs text-slate-400">Assign maximum marks here for each question type and difficulty. These examination-specific marks do not change the question bank.</p>
                  <div className="overflow-x-auto"><table className="w-full min-w-[650px] text-left text-xs">
                    <thead><tr className="border-b border-white/10 text-slate-400"><th className="p-2">Difficulty</th>{questionTypes.map((type) => <th key={type} className="p-2">{type}</th>)}</tr></thead>
                    <tbody>{difficultyLevels.map((level) => <tr key={level} className="border-b border-white/5"><th className="p-2 capitalize text-slate-300">{level}</th>{questionTypes.map((type) => { const key = `${level}|${type}`; return <td key={key} className="p-2"><input type="number" min="0.01" step="0.01" value={groupMarks[key] ?? ""} onChange={(event) => setGroupMarks((current) => ({ ...current, [key]: event.target.value }))} placeholder="Marks" className="w-20 rounded-lg border border-slate-700 bg-slate-900 px-2 py-2 text-white" aria-label={`${level} ${type} maximum marks`} /></td>; })}</tr>)}</tbody>
                  </table></div>
                </div>}
              </div>

              </section>
              <section className="min-w-0 rounded-xl border border-white/10 bg-slate-800/60 p-5">
                <h3 className="font-semibold">Examination Settings</h3>
              <div className="mt-4 grid gap-4 sm:grid-cols-2">
                <label className="flex items-center gap-3 text-sm sm:col-span-2"><input type="checkbox" checked={randomizeQuestions} onChange={(event) => setRandomizeQuestions(event.target.checked)} className="h-4 w-4" />Randomized question selection</label>
                <p className="text-xs text-slate-400 sm:col-span-2">When enabled, the system randomly selects questions from this examination's configured question pool for each student's paper. When disabled, each paper follows the configured question-bank order.</p>
                <label className="flex items-center gap-3 text-sm"><input type="radio" name="questionMode" checked={!useGroupCounts} onChange={() => setUseGroupCounts(false)} className="h-4 w-4" />Select a total number of questions (any type and difficulty)</label>
                <label className="flex items-center gap-3 text-sm"><input type="radio" name="questionMode" checked={useGroupCounts} onChange={() => setUseGroupCounts(true)} className="h-4 w-4" />Select question counts by type and difficulty</label>
              {!useGroupCounts && <div>
                <label htmlFor="totalQuestions" className="mb-2 block text-sm font-medium">
                  Total number of questions
                </label>
                <input
                  id="totalQuestions"
                  type="number"
                  min="1"
                  step="1"
                  value={totalQuestions}
                  onChange={(event) => setTotalQuestions(event.target.value)}
                  placeholder="Enter total question count"
                  className="w-full rounded-lg border border-slate-700 bg-slate-800 px-4 py-3 outline-none focus:border-blue-500"
                />
                <p className="mt-2 text-xs text-slate-400">Questions of every type and difficulty are eligible. You can add questions from any available question bank; the student paper will contain this total number of questions. Randomization selects the questions for each student from the eligible pool.</p>
              </div>}
              {useGroupCounts && (
                <div className="mt-4 overflow-x-auto">
                  <p className="mb-3 text-xs text-slate-400">Only the question type and difficulty groups with a positive count are eligible. You can add more eligible questions than the required paper size; each student receives the configured number from each group, selected according to the randomization setting.</p>
                  <table className="w-full min-w-[720px] text-left text-xs">
                    <thead>
                      <tr className="border-b border-white/10 text-slate-400">
                        <th className="p-2">Difficulty</th>
                        {questionTypes.map((type) => <th key={type} className="p-2">{type}</th>)}
                      </tr>
                    </thead>
                    <tbody>
                      {difficultyLevels.map((level) => (
                        <tr key={level} className="border-b border-white/5">
                          <th className="p-2 capitalize text-slate-300">{level}</th>
                          {questionTypes.map((type) => {
                            const key = `${level}|${type}`;
                            return (
                              <td key={key} className="p-2">
                                <input
                                  type="number"
                                  min="0"
                                  step="1"
                                  value={groupCounts[key] ?? "0"}
                                  onChange={(event) => setGroupCounts((current) => ({ ...current, [key]: event.target.value }))}
                                  className="w-20 rounded-lg border border-slate-700 bg-slate-900 px-2 py-2 text-white"
                                  aria-label={`${level} ${type} question count`}
                                />
                              </td>
                            );
                          })}
                        </tr>
                      ))}
                    </tbody>
                  </table>
                  <p className="mt-3 text-xs text-cyan-300">
                    Total selected questions: {Object.values(groupCounts).reduce((sum, value) => sum + (Number(value) || 0), 0)}
                  </p>
                </div>
              )}
              </div>
              </section>
            </div>
            <div className="grid items-start gap-5 lg:grid-cols-2">
            <div className="rounded-xl border border-white/10 bg-slate-800/60 p-5">
              <h3 className="font-semibold">Examination Settings</h3>

              <div className="mt-4 space-y-4">
                <label className="flex items-center gap-3 text-sm text-slate-300">
                  <input
                    type="checkbox"
                    checked={negativeMarking}
                    onChange={(event) =>
                      setNegativeMarking(event.target.checked)
                    }
                    className="h-4 w-4"
                  />
                  Enable negative marking
                </label>

                <label className="flex items-center gap-3 text-sm text-slate-300">
                  <input
                    type="checkbox"
                    checked={proctoringEnabled}
                    onChange={(event) =>
                      setProctoringEnabled(event.target.checked)
                    }
                    className="h-4 w-4"
                  />
                  Enable AI-assisted proctoring
                </label>
              </div>
            </div>
            {proctoringEnabled && (
              <div className="grid gap-5 sm:grid-cols-2">
                <div>
                  <label
                    htmlFor="gazeSensitivity"
                    className="mb-2 block text-sm font-medium"
                  >
                    Gaze tracking sensitivity (0–1)
                  </label>

                  <input
                    id="gazeSensitivity"
                    type="number"
                    min="0"
                    max="1"
                    step="0.05"
                    value={gazeSensitivity}
                    onChange={(event) =>
                      setGazeSensitivity(event.target.value)
                    }
                    className="w-full rounded-lg border border-slate-700 bg-slate-800 px-4 py-3 outline-none focus:border-blue-500"
                  />
                </div>

                <div>
                  <label
                    htmlFor="maxTabWarnings"
                    className="mb-2 block text-sm font-medium"
                  >
                    Maximum tab-switch warnings
                  </label>

                  <input
                    id="maxTabWarnings"
                    type="number"
                    min="0"
                    step="1"
                    value={maxTabWarnings}
                    onChange={(event) =>
                      setMaxTabWarnings(event.target.value)
                    }
                    className="w-full rounded-lg border border-slate-700 bg-slate-800 px-4 py-3 outline-none focus:border-blue-500"
                  />
                </div>
              </div>
            )}
            </div>
            <section className="rounded-xl border border-amber-400/30 bg-amber-400/5 p-5">
              <h3 className="text-lg font-semibold text-amber-200">Suspicious Activity Limits</h3>
              <p className="mt-2 text-sm text-slate-300">Set an independent maximum for each recorded activity. Reaching a limit pauses and blocks the student's attempt and sends an unblock request to the examination creator. Set 0 to disable automatic blocking for an activity.</p>
              <div className="mt-4 grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
                {suspiciousActivityTypes.map(([key, label]) => (
                  <label key={key} className="block text-sm">
                    <span className="mb-2 block text-slate-200">{label}</span>
                    <input
                      type="number"
                      min="0"
                      max="100"
                      step="1"
                      value={suspiciousLimits[key] ?? "3"}
                      onChange={(event) => setSuspiciousLimits((current) => ({ ...current, [key]: event.target.value }))}
                      className="w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 text-white"
                      aria-label={`Maximum ${label} occurrences`}
                    />
                  </label>
                ))}
              </div>
              <p className="mt-3 text-xs text-slate-400">Only recorded proctoring events count. Network interruptions and manual pauses do not count as suspicious activity.</p>
            </section>
            <button
              type="submit"
              disabled={creating}
              className="rounded-lg bg-blue-600 px-6 py-3 font-semibold transition hover:bg-blue-500 disabled:opacity-60"
            >
              {creating ? "Creating Examination..." : "Create Examination"}
            </button>
          </form>
        </section>

      </div>
    </main>
  );
  }
  
