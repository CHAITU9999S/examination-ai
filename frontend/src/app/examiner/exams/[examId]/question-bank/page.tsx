"use client";
import { formatISTDateTime } from "@/lib/utils";

import { FormEvent, useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import ActionProgressBar from "@/components/ActionProgressBar";
import { useParams, useRouter } from "next/navigation";

const API_URL = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

type QuestionType = "MCQ" | "multi_select" | "short_answer" | "long_answer" | "image_upload";
type Difficulty = "easy" | "medium" | "hard";

interface BankQuestion {
  question_id: number;
  question_order: number;
  source_question_id?: number | null;
  question_text: string;
  question_type: QuestionType;
  subject?: string | null;
  difficulty: Difficulty;
  marks: number;
  negative_marks?: number;
  tags?: string[];
  expected_answer?: string | null;
  model_answer_text?: string | null;
  question_image_available?: boolean;
  options?: { id: number; option_text: string; is_correct: boolean }[];
  question_time_limit_seconds?: number | null;
  is_mandatory?: boolean;
}
interface Student {
  id: number;
  full_name: string;
  email: string;
}
interface PaperPoolCounts { generated: number; allocated: number; remaining: number; }
interface AssignedStudent extends Student {
  student_id: number;
  is_active: boolean;
  session_status?: string | null;
}
interface ExamConfiguration {
  title: string;
  subject: string;
  duration_minutes: number | null;
  total_questions: number | null;
  total_marks?: number | null;
  randomize_questions: boolean;
  selection_rules: Record<string, unknown>;
  start_time: string;
  end_time: string;
  published_at?: string | null;
  negative_marking: boolean;
  proctoring_enabled: boolean;
  gaze_tracking_sensitivity: number | null;
  max_tab_switch_warnings: number | null;
  can_edit: boolean;
  can_manage?: boolean;
  created_by_name?: string;
  created_by_role?: string;
}
type QuestionSettingsDraft = { maximumMarks: string; negativeMarks: string };

const INDIA_TIME_ZONE = "Asia/Kolkata";

function toISTDateTimeLocal(value?: string | null) {
  if (!value) return "";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "";
  const istDate = new Date(date.getTime() + 330 * 60 * 1000);
  const pad = (part: number) => String(part).padStart(2, "0");
  return `${istDate.getUTCFullYear()}-${pad(istDate.getUTCMonth() + 1)}-${pad(istDate.getUTCDate())}T${pad(istDate.getUTCHours())}:${pad(istDate.getUTCMinutes())}`;
}

function istDateTimeToIso(value: string) {
  const withSeconds = value.length === 16 ? `${value}:00` : value;
  const date = new Date(`${withSeconds}+05:30`);
  if (Number.isNaN(date.getTime())) throw new Error("Enter a valid IST schedule time.");
  return date.toISOString();
}

const configDifficulties = ["easy", "medium", "hard"] as const;
const configQuestionTypes = ["MCQ", "multi_select", "short_answer", "long_answer", "image_upload"] as const;
const defaultConfigGroupCounts: Record<string, string> = Object.fromEntries(
  configDifficulties.flatMap((difficulty) =>
    configQuestionTypes.map((type) => [`${difficulty}|${type}`, "0"])
  )
);
const defaultConfigGroupMarks: Record<string, string> = Object.fromEntries(
  configDifficulties.flatMap((difficulty) =>
    configQuestionTypes.map((type) => [`${difficulty}|${type}`, ""])
  )
);
const fieldClass = "w-full rounded-lg border border-slate-700 bg-slate-800 px-3 py-2.5 text-sm text-white outline-none focus:border-cyan-500";
const cardClass = "rounded-2xl border border-white/10 bg-slate-900 p-3 sm:p-4";

// Keep only selection-rule fields supported by the backend. Older saved exams
// may contain retired keys; forwarding those keys makes an otherwise valid save fail.
const supportedSelectionRuleKeys = new Set([
  "difficulty", "difficulty_counts", "question_type_counts", "group_counts",
  "question_time_limits", "marks_by_group", "marks_mode", "question_marks",
  "negative_marks_by_question", "mandatory_questions_enabled", "mandatory_question_count",
  "difficulty_distribution", "instructions", "exam_instructions",
  "mandatory_question_type", "mandatory_question_difficulty", "mandatory_question_marks",
  "question_source_mode", "pdf_source_ids",
]);

function retainSupportedSelectionRules(rules: Record<string, unknown>) {
  return Object.fromEntries(
    Object.entries(rules).filter(([key]) => supportedSelectionRuleKeys.has(key))
  ) as Record<string, unknown>;
}

function SectionFeedback({ error, message }: { error?: string; message?: string }) {
  if (!error && !message) return null;
  return <div role={error ? "alert" : "status"} className={`rounded-lg border px-3 py-2 text-sm ${error ? "border-red-500/30 bg-red-500/10 text-red-300" : "border-emerald-500/30 bg-emerald-500/10 text-emerald-300"}`}>{error || message}</div>;
}

export default function ExamQuestionBankPage() {
  const params = useParams<{ examId: string }>();
  const router = useRouter();
  const examId = String(params.examId || "");

  const [questions, setQuestions] = useState<BankQuestion[]>([]);
  const [examConfig, setExamConfig] = useState<ExamConfiguration | null>(null);
  const [scheduleDraft, setScheduleDraft] = useState({ start_time: "", end_time: "" });
  const [questionMarksByGroup, setQuestionMarksByGroup] = useState<Record<string, string>>({});
  const [questionMarksLocked, setQuestionMarksLocked] = useState(false);
  const [questionSettingsDrafts, setQuestionSettingsDrafts] = useState<Record<number, QuestionSettingsDraft>>({});
  const [useConfigGroupCounts, setUseConfigGroupCounts] = useState(false);
  const [useConfigOverallTimer, setUseConfigOverallTimer] = useState(true);
  const [useConfigQuestionTimers, setUseConfigQuestionTimers] = useState(false);
  const [configQuestionTimeLimits, setConfigQuestionTimeLimits] = useState<Record<string, string>>({});
  const [usesLegacyTypeDifficulty, setUsesLegacyTypeDifficulty] = useState(false);
  const [configGroupCounts, setConfigGroupCounts] = useState<Record<string, string>>(defaultConfigGroupCounts);
  const [configMarksMode, setConfigMarksMode] = useState<"total" | "question_groups" | "question_bank">("question_bank");
  const [configGroupMarks, setConfigGroupMarks] = useState<Record<string, string>>(defaultConfigGroupMarks);
  const [staffRole, setStaffRole] = useState<"admin" | "examiner">("examiner");
  const [students, setStudents] = useState<Student[]>([]);
  const [assignedStudents, setAssignedStudents] = useState<AssignedStudent[]>([]);
  const [paperPoolCounts, setPaperPoolCounts] = useState<PaperPoolCounts>({ generated: 0, allocated: 0, remaining: 0 });
  const [selectedStudents, setSelectedStudents] = useState<number[]>([]);
  const [questionText, setQuestionText] = useState("");
  const [questionType, setQuestionType] = useState<QuestionType>("MCQ");
  const [difficulty, setDifficulty] = useState<Difficulty>("medium");
  const [marks, setMarks] = useState("1");
  const [negativeMarks, setNegativeMarks] = useState("0");
  const [subject, setSubject] = useState("");
  const [expectedAnswer, setExpectedAnswer] = useState("");
  const [modelAnswer, setModelAnswer] = useState("");
  const [tags, setTags] = useState("");
  const [options, setOptions] = useState(["", "", "", ""]);
  const [correctOption, setCorrectOption] = useState("0");
  const [correctOptions, setCorrectOptions] = useState<number[]>([0]);
  const [promptImage, setPromptImage] = useState<File | null>(null);
  const [filterType, setFilterType] = useState("all");
  const [filterDifficulty, setFilterDifficulty] = useState("all");
  const [loading, setLoading] = useState(true);
  const [working, setWorking] = useState(false);
  const [workingSection, setWorkingSection] = useState<string | null>(null);
  const [activeView, setActiveView] = useState<"edit" | "questions" | "create-question" | "assignments">("edit");
  useEffect(() => {
    const syncView = () => {
      const requestedView = new URLSearchParams(window.location.search).get("view");
      const validViews = ["questions", "create-question", "assignments"];
      setActiveView(validViews.includes(requestedView || "") ? requestedView as "questions" | "create-question" | "assignments" : "edit");
      const remaining = Number(new URLSearchParams(window.location.search).get("manualAddRemaining") || 0);
      setManualAddRemaining(Number.isInteger(remaining) && remaining > 0 ? remaining : 0);
      const requestedType = new URLSearchParams(window.location.search).get("questionType");
      const requestedDifficulty = new URLSearchParams(window.location.search).get("difficulty");
      if (configQuestionTypes.includes(requestedType as QuestionType)) setQuestionType(requestedType as QuestionType);
      if (configDifficulties.includes(requestedDifficulty as Difficulty)) setDifficulty(requestedDifficulty as Difficulty);
    };
    syncView();
    window.addEventListener("popstate", syncView);
    return () => window.removeEventListener("popstate", syncView);
  }, []);
  function navigateToView(view: "edit" | "questions" | "create-question" | "assignments") {
    setActiveView(view);
    const url = new URL(window.location.href);
    if (view === "edit") url.searchParams.delete("view");
    else url.searchParams.set("view", view);
    if (view !== "create-question") {
      url.searchParams.delete("manualAddRemaining");
      url.searchParams.delete("questionType");
      url.searchParams.delete("difficulty");
      setManualAddRemaining(0);
    }
    const nextUrl = url.pathname + url.search + url.hash;
    if (view === "edit") window.history.replaceState({ examEditView: view }, "", nextUrl);
    else window.history.pushState({ examEditView: view }, "", nextUrl);
  }

  function navigateToManualAdd(suggestion: { missing_count: number; question_type?: string | null; difficulty?: string | null }) {
    const count = Math.max(1, Number(suggestion.missing_count) || 1);
    setManualAddRemaining(count);
    if (configQuestionTypes.includes(suggestion.question_type as QuestionType)) setQuestionType(suggestion.question_type as QuestionType);
    if (configDifficulties.includes(suggestion.difficulty as Difficulty)) setDifficulty(suggestion.difficulty as Difficulty);
    const url = new URL(window.location.href);
    url.searchParams.set("view", "create-question");
    url.searchParams.set("manualAddRemaining", String(count));
    if (suggestion.question_type) url.searchParams.set("questionType", suggestion.question_type);
    else url.searchParams.delete("questionType");
    if (suggestion.difficulty) url.searchParams.set("difficulty", suggestion.difficulty);
    else url.searchParams.delete("difficulty");
    window.history.pushState({ examEditView: "create-question" }, "", url.pathname + url.search + url.hash);
    setActiveView("create-question");
  }
  const [error, setError] = useState("");
  const [sectionFeedback, setSectionFeedback] = useState<Record<string, { error?: string; message?: string }>>({});
  const setSectionError = (section: string, error: string) => setSectionFeedback((current) => ({ ...current, [section]: { error } }));
  const setSectionMessage = (section: string, message: string) => setSectionFeedback((current) => ({ ...current, [section]: { message } }));
  const clearSectionFeedback = (section: string) => setSectionFeedback((current) => ({ ...current, [section]: {} }));
  const [validationResult, setValidationResult] = useState<{ valid: boolean; message: string; issues: string[]; suggestions: string[]; solutionIssueIndexes: number[]; manualAddSuggestions: { missing_count: number; question_type?: string | null; difficulty?: string | null; label: string }[]; assignedStudentCount?: number; distinctPapersProven?: number; maximumPaperCapacity?: number; distinctPapersRequired?: number; paperCapacityShortfall?: number; papersPreGenerated?: number; capacityCalculationError?: string } | null>(null);
  const [capacityJob, setCapacityJob] = useState<{ status: string; found_count: number; target_count?: number; error?: string | null } | null>(null);
  const [capacityTargetCount, setCapacityTargetCount] = useState("0");
  const [capacityBusy, setCapacityBusy] = useState(false);
  const [validationBusy, setValidationBusy] = useState(false);
  const [manualAddRemaining, setManualAddRemaining] = useState(0);
  const [configurationSolution, setConfigurationSolution] = useState<{ issueIndex: number; explanation: string; aiReview: { analysis: string; checks: string[]; available?: boolean } | null; changes: string[]; totalQuestions: number; totalMarks: number | null; selectionRules: Record<string, unknown> } | null>(null);

  const maximumMarksPerStudent = useMemo(() => {
    if (!examConfig) return null;
    if (configMarksMode === "total" && examConfig.total_marks != null) {
      return Number(examConfig.total_marks);
    }

    const savedRules = examConfig.selection_rules && typeof examConfig.selection_rules === "object"
      ? examConfig.selection_rules as Record<string, unknown>
      : {};
    const savedCounts = savedRules.group_counts && typeof savedRules.group_counts === "object"
      ? savedRules.group_counts as Record<string, number>
      : null;
    const draftCounts = Object.fromEntries(
      Object.entries(configGroupCounts).map(([key, value]) => [key, Number(value) || 0])
    );
    const hasDraftCounts = Object.values(draftCounts).some((count) => count > 0);
    const counts = savedCounts && Object.keys(savedCounts).length
      ? savedCounts
      : useConfigGroupCounts && hasDraftCounts ? draftCounts : null;
    const questionMark = (question: BankQuestion) => configMarksMode === "question_groups"
      ? Number(configGroupMarks[question.difficulty + "|" + question.question_type] || questionMarksByGroup[question.difficulty + "|" + question.question_type] || question.marks || 0)
      : Number(question.marks || 0);

    if (counts) {
      let total = 0;
      for (const [key, rawCount] of Object.entries(counts)) {
        const count = Math.max(0, Number(rawCount) || 0);
        if (!count) continue;
        const [level, type] = key.split("|");
        const group = questions
          .filter((question) => question.difficulty === level && question.question_type === type)
          .map(questionMark)
          .sort((a, b) => b - a);
        if (group.length < count) return null;
        total += group.slice(0, count).reduce((sum, value) => sum + value, 0);
      }
      return Number(total.toFixed(2));
    }

    const required = Math.max(0, Number(examConfig.total_questions) || 0);
    if (!required || questions.length < required) return null;
    const selectedMarks = questions.map(questionMark).sort((a, b) => b - a).slice(0, required);
    return Number(selectedMarks.reduce((sum, value) => sum + value, 0).toFixed(2));
  }, [examConfig, configMarksMode, useConfigGroupCounts, configGroupCounts, configGroupMarks, questionMarksByGroup, questions]);

  const getHeaders = useCallback(() => {
    const token = localStorage.getItem("examguard_access_token");
    if (!token) {
      router.replace("/login");
      return null;
    }
    return { Authorization: `Bearer ${token}`, "Content-Type": "application/json" };
  }, [router]);

  const request = useCallback(async (url: string, init: RequestInit = {}) => {
    const headers = getHeaders();
    if (!headers) throw new Error("Your session has expired. Please sign in again.");
    const response = await fetch(`${API_URL}${url}`, {
      ...init,
      headers: { ...headers, ...(init.headers || {}) },
      cache: "no-store",
    });
    const data = await response.json().catch(() => ({}));
    if (response.status === 401 || response.status === 403) {
      if (response.status === 401) router.replace("/login");
    }
    if (!response.ok) throw new Error(data.detail || "The request could not be completed.");
    return data;
  }, [getHeaders, router]);

  const loadAll = useCallback(async () => {
    if (!/^\d+$/.test(examId)) {
      setError("Invalid examination ID.");
      setLoading(false);
      return;
    }
    setLoading(true);
    setError("");
    try {
      const [profile, bank, config, marksSettings] = await Promise.all([
        request("/users/me"),
        request(`/exams/${examId}/questions`),
        request(`/exams/${examId}`),
        request(`/exams/${examId}/question-marks`),
      ]);
      setStaffRole(profile.role === "admin" ? "admin" : "examiner");
      const savedStartTime = toISTDateTimeLocal(config.start_time);
      const savedEndTime = toISTDateTimeLocal(config.end_time);
      setExamConfig({
        ...config,
        subject: config.subject || "",
        start_time: savedStartTime,
        end_time: savedEndTime,
      });
      setScheduleDraft({ start_time: savedStartTime, end_time: savedEndTime });
      setSubject(config.subject || "");
      const savedRules = config.selection_rules && typeof config.selection_rules === "object"
        ? config.selection_rules as Record<string, unknown>
        : {};
      const savedGroupCounts = savedRules.group_counts as Record<string, number> | undefined;
      const savedMarksByGroup = savedRules.marks_by_group as Record<string, number> | undefined;
      const savedMarksMode = savedRules.marks_mode;
      setConfigMarksMode(
        savedMarksMode === "total" || savedMarksMode === "question_groups" || savedMarksMode === "question_bank"
          ? savedMarksMode
          : config.total_marks != null ? "total" : savedMarksByGroup && Object.keys(savedMarksByGroup).length ? "question_groups" : "question_bank"
      );
      setConfigGroupMarks({ ...defaultConfigGroupMarks, ...Object.fromEntries(Object.entries(savedMarksByGroup || {}).map(([key, value]) => [key, String(value)])) });
      setUseConfigGroupCounts(Boolean(savedGroupCounts));
      setUseConfigOverallTimer(config.duration_minutes != null);
      const savedQuestionTimes = savedRules.question_time_limits as Record<string, number> | undefined;
      setUseConfigQuestionTimers(Boolean(savedQuestionTimes && Object.keys(savedQuestionTimes).length));
      setConfigQuestionTimeLimits(Object.fromEntries(Object.entries(savedQuestionTimes || {}).map(([key, value]) => [key, String(value)])));
      // The current configuration supports only unrestricted total-count mode or explicit group counts.
      // Legacy single-filter settings are cleared when the creator saves the updated configuration.\n      setUsesLegacyTypeDifficulty(false);
      setConfigGroupCounts({
        ...defaultConfigGroupCounts,
        ...(savedGroupCounts
          ? Object.fromEntries(Object.entries(savedGroupCounts).map(([key, value]) => [key, String(value)]))
          : {}),
      });
      setQuestionMarksByGroup(
        Object.fromEntries(
          Object.entries(marksSettings.marks_by_group || {}).map(([key, value]) => [key, String(value)])
        )
      );
      setQuestionMarksLocked(Boolean(marksSettings.has_started_sessions));
      const loadedQuestions: BankQuestion[] = Array.isArray(bank.questions) ? bank.questions : [];
      setQuestions(loadedQuestions);
      const savedIndividualMarks = marksSettings.question_marks && typeof marksSettings.question_marks === "object"
        ? marksSettings.question_marks as Record<string, number>
        : {};
      const savedNegativeMarks = marksSettings.negative_marks_by_question && typeof marksSettings.negative_marks_by_question === "object"
        ? marksSettings.negative_marks_by_question as Record<string, number>
        : {};
      setQuestionSettingsDrafts(Object.fromEntries(loadedQuestions.map((question) => [question.question_id, {
        maximumMarks: String(savedIndividualMarks[String(question.question_id)] ?? question.marks),
        negativeMarks: String(savedNegativeMarks[String(question.question_id)] ?? question.negative_marks ?? 0),
      }])));

      if (!config.can_manage) {
        setStudents([]);
        setAssignedStudents([]);
        return;
      }

      const [eligible, assigned] = await Promise.all([
        request(`/exams/${examId}/eligible-students`),
        request(`/exams/${examId}/assignments`),
      ]);
      setStudents(Array.isArray(eligible.students) ? eligible.students : []);
      setAssignedStudents(Array.isArray(assigned.students) ? assigned.students : []);
      setPaperPoolCounts(assigned.paper_pool_counts || { generated: 0, allocated: 0, remaining: 0 });
      // The assignments endpoint supplies capacity directly, so this value remains
      // visible even if the separate validation request fails.
      if (config.randomize_questions && assigned.maximum_paper_capacity != null) {
        setValidationResult((current) => ({
          valid: current?.valid ?? false,
          message: current?.message || "Maximum distinct-paper capacity loaded.",
          issues: current?.issues || [],
          suggestions: current?.suggestions || [],
          solutionIssueIndexes: current?.solutionIssueIndexes || [],
          manualAddSuggestions: current?.manualAddSuggestions || [],
          assignedStudentCount: Number(assigned.active_assigned_student_count ?? assigned.students?.filter((student: { is_active?: boolean }) => student.is_active).length ?? 0),
          distinctPapersProven: Number(assigned.maximum_paper_capacity),
          maximumPaperCapacity: Number(assigned.maximum_paper_capacity),
          distinctPapersRequired: current?.distinctPapersRequired ?? 0,
          paperCapacityShortfall: current?.paperCapacityShortfall ?? 0,
          papersPreGenerated: current?.papersPreGenerated ?? 0,
        }));
      }

      // Restore any active or completed background capacity calculation without
      // blocking this page on a synchronous combinatorial search.
      if (config.randomize_questions) {
        try {
          const job = await request(`/exams/${examId}/capacity-calculation`);
          setCapacityJob(job);
          if (job.status === "completed" || job.status === "target_reached") {
            setValidationResult((current) => ({
              valid: current?.valid ?? true,
              message: job.status === "target_reached"
                ? "The requested valid-paper target was reached. This is a lower bound, not a proven maximum."
                : "Capacity search completed.",
              issues: current?.issues || [], suggestions: current?.suggestions || [],
              solutionIssueIndexes: current?.solutionIssueIndexes || [],
              manualAddSuggestions: current?.manualAddSuggestions || [],
              assignedStudentCount: Number(assigned.active_assigned_student_count ?? 0),
              distinctPapersProven: Number(job.found_count || 0),
              maximumPaperCapacity: job.status === "completed" ? Number(job.found_count || 0) : undefined,
            }));
          }
        } catch (capacityError) {
          setSectionError("validation", capacityError instanceof Error ? capacityError.message : "Unable to load capacity calculation status.");
        }
      } else {
        setCapacityJob(null);
        setValidationResult(null);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Unable to load the examination.");
    } finally {
      setLoading(false);
    }
  }, [examId, request]);

  useEffect(() => { void loadAll(); }, [loadAll]);

  useEffect(() => {
    if (!capacityJob || !["queued", "running", "paused"].includes(capacityJob.status)) return;
    const timer = window.setTimeout(async () => {
      try {
        const latest = await request(`/exams/${examId}/capacity-calculation`);
        setCapacityJob(latest);
        if (latest.status === "completed" || latest.status === "target_reached") {
          setValidationResult((current) => ({
            valid: current?.valid ?? true,
            message: latest.status === "target_reached"
              ? "Requested target reached. The count is a valid lower bound, not a proven maximum."
              : "Capacity search completed.",
            issues: current?.issues || [], suggestions: current?.suggestions || [],
            solutionIssueIndexes: current?.solutionIssueIndexes || [],
            manualAddSuggestions: current?.manualAddSuggestions || [],
            assignedStudentCount: current?.assignedStudentCount || 0,
            distinctPapersProven: Number(latest.found_count || 0),
            maximumPaperCapacity: latest.status === "completed" ? Number(latest.found_count || 0) : undefined,
          }));
        }
      } catch (pollError) {
        setSectionError("validation", pollError instanceof Error ? pollError.message : "Unable to refresh capacity progress.");
      }
    }, 1200);
    return () => window.clearTimeout(timer);
  }, [capacityJob, examId, request]);

  const filteredQuestions = useMemo(() => questions.filter((question) =>
    (filterType === "all" || question.question_type === filterType) &&
    (filterDifficulty === "all" || question.difficulty === filterDifficulty)
  ), [questions, filterType, filterDifficulty]);

  const questionMarkGroups = useMemo(() => {
    const groups: Record<string, { questionType: QuestionType; difficulty: Difficulty; count: number }> = {};
    for (const question of questions) {
      const key = `${question.difficulty}|${question.question_type}`;
      if (!groups[key]) {
        groups[key] = {
          questionType: question.question_type,
          difficulty: question.difficulty,
          count: 0,
        };
      }
      groups[key].count += 1;
    }
    return Object.entries(groups).map(([key, group]) => ({ key, ...group }));
  }, [questions]);

  function toggleStudent(id: number) {
    setSelectedStudents((current) => current.includes(id) ? current.filter((value) => value !== id) : [...current, id]);
  }
  function toggleCorrect(index: number) {
    setCorrectOptions((current) => current.includes(index) ? current.filter((value) => value !== index) : [...current, index]);
  }

  async function addQuestion(event: FormEvent<HTMLFormElement>) {
    clearSectionFeedback("question");
    event.preventDefault();
    setSectionError("question", "");
    setSectionMessage("question", "");
    const objective = questionType === "MCQ" || questionType === "multi_select";
    const cleanedOptions = options.map((item) => item.trim());
    if (!questionText.trim() || !subject.trim()) {
      setSectionError("question", "Enter the question and subject.");
      return;
    }
    if (objective && (cleanedOptions.some((item) => !item) || cleanedOptions.length < 2)) {
      setSectionError("question", "Complete all four objective options.");
      return;
    }
    if (questionType === "MCQ" && !Number.isInteger(Number(correctOption))) {
      setSectionError("question", "Choose the correct option.");
      return;
    }
    if (questionType === "multi_select" && correctOptions.length === 0) {
      setSectionError("question", "Select at least one correct option.");
      return;
    }
    const groupKey = difficulty + "|" + questionType;
    const questionMarksValue = configMarksMode === "question_groups"
      ? Number(configGroupMarks[groupKey])
      : Number(marks);
    if (!Number.isFinite(questionMarksValue) || questionMarksValue <= 0) {
      setSectionError("question", configMarksMode === "question_groups"
        ? "Set positive marks for this question's type/difficulty group in Examination Settings first."
        : "Enter positive original question-bank marks.");
      return;
    }
    setWorkingSection("question"); setWorking(true);
    try {
      const payload: Record<string, unknown> = {
        question_text: questionText.trim(),
        question_type: questionType,
        subject: subject.trim(),
        difficulty,
        marks: questionMarksValue,
        negative_marks: examConfig?.negative_marking ? Number(negativeMarks) : 0,
        expected_answer: expectedAnswer.trim() || null,
        model_answer_text: modelAnswer.trim() || null,
        tags: tags.split(",").map((tag) => tag.trim()).filter(Boolean),
      };
      if (objective) payload.options = cleanedOptions;
      if (questionType === "MCQ") payload.correct_option_index = Number(correctOption);
      if (questionType === "multi_select") payload.correct_option_indices = correctOptions;
      const created = await request(`/exams/${examId}/questions`, {
        method: "POST",
        body: JSON.stringify(payload),
      });
      if (promptImage) {
        const form = new FormData();
        form.append("file", promptImage);
        const headers = getHeaders();
        if (!headers) return;
        const imageResponse = await fetch(`${API_URL}/questions/${created.question_id}/image`, {
          method: "POST",
          headers: { Authorization: headers.Authorization },
          body: form,
        });
        const imageData = await imageResponse.json().catch(() => ({}));
        if (!imageResponse.ok) throw new Error(imageData.detail || "Question saved, but its prompt image upload failed.");
      }
      setQuestionText("");
      setNegativeMarks("0");
      setExpectedAnswer("");
      setModelAnswer("");
      setTags("");
      setOptions(["", "", "", ""]);
      setPromptImage(null);
      await loadAll();
      if (manualAddRemaining > 1) {
        const remaining = manualAddRemaining - 1;
        setManualAddRemaining(remaining);
        const url = new URL(window.location.href);
        url.searchParams.set("manualAddRemaining", String(remaining));
        window.history.replaceState({ examEditView: "create-question" }, "", url.pathname + url.search + url.hash);
        setSectionMessage("question", `Question added. Please add ${remaining} more question(s) to complete this suggested correction.`);
      } else {
        setManualAddRemaining(0);
        setSectionMessage("question", "Question added to this examination bank.");
        navigateToView("questions");
      }
    } catch (err) {
      setSectionError("question", err instanceof Error ? err.message : "Unable to add question.");
    } finally {
      setWorkingSection(null); setWorking(false);
    }
  }

  function toggleMandatoryQuestion(questionId: number, isMandatory: boolean) {
    setQuestions((current) => current.map((question) =>
      question.question_id === questionId ? { ...question, is_mandatory: isMandatory } : question
    ));
    setSectionError("questions", "");
    setSectionMessage("questions", "Mandatory selection is pending. Save all question changes to apply it.");
  }

  async function removeQuestion(questionId: number) {
    clearSectionFeedback("questions");
    if (!window.confirm("Remove this question from this examination bank? Original/source questions will be preserved.")) return;
    setWorkingSection("questions"); setWorking(true); setSectionError("questions", ""); setSectionMessage("questions", "");
    try {
      await request(`/exams/${examId}/questions/${questionId}`, { method: "DELETE" });
      setSectionMessage("questions", "Question removed from this examination bank.");
      await loadAll();
    } catch (err) {
      setSectionError("questions", err instanceof Error ? err.message : "Unable to remove question.");
    } finally { setWorkingSection(null); setWorking(false); }
  }

  async function updateExamConfiguration(event: FormEvent<HTMLFormElement>) {
    clearSectionFeedback("configuration");
    event.preventDefault();
    if (!examConfig) return;
    const parsedQuestionTimes = useConfigQuestionTimers
      ? Object.fromEntries(Object.entries(configQuestionTimeLimits).filter(([, value]) => value.trim() !== "").map(([key, value]) => [key, Number(value)])) as Record<string, number>
      : {};
    if (Object.values(parsedQuestionTimes).some((value) => !Number.isInteger(value) || value < 1 || value > 7200)) {
      setSectionError("configuration", "Each question-group time must be a whole number of seconds between 1 and 7200.");
      return;
    }
    if (useConfigQuestionTimers && Object.keys(parsedQuestionTimes).length === 0) {
      setSectionError("configuration", "Enter at least one question-group time limit.");
      return;
    }
    if (!useConfigOverallTimer && !useConfigQuestionTimers) {
      setSectionError("configuration", "Select an overall examination timer, question timers, or both.");
      return;
    }
    if (useConfigOverallTimer && (!Number.isInteger(examConfig.duration_minutes) || Number(examConfig.duration_minutes) <= 0)) {
      setSectionError("configuration", "Overall examination time must be a positive whole number of minutes.");
      return;
    }
    const existingRules = examConfig.selection_rules || {};
    let parsedGroupCounts: Record<string, number> | null = null;
    let selectionRules: Record<string, unknown> = retainSupportedSelectionRules(existingRules);
    let totalMarks: number | null = null;
    delete selectionRules.question_time_limits;
    delete selectionRules.marks_by_group;
    if (configMarksMode !== "total") delete selectionRules.question_marks;
    if (!usesLegacyTypeDifficulty) {
      delete selectionRules.difficulty;
      delete selectionRules.difficulty_counts;
      delete selectionRules.question_type_counts;
    }

    selectionRules.marks_mode = configMarksMode;
    if (configMarksMode === "total" || configMarksMode === "question_bank") {
      totalMarks = examConfig.total_marks == null ? null : Number(examConfig.total_marks);
      if (totalMarks === null || !Number.isFinite(totalMarks) || totalMarks <= 0) {
        setSectionError("configuration", "Enter a positive Total Marks value.");
        return;
      }
    } else if (configMarksMode === "question_groups") {
      const parsedMarks = Object.fromEntries(
        Object.entries(configGroupMarks).filter(([, value]) => value.trim() !== "")
          .map(([key, value]) => [key, Number(value)])
      ) as Record<string, number>;
      if (!Object.keys(parsedMarks).length || Object.values(parsedMarks).some((value) => !Number.isFinite(value) || value <= 0)) {
        setSectionError("configuration", "Enter positive marks for the question type/difficulty groups used by this examination.");
        return;
      }
      if (useConfigGroupCounts) {
        const unmarkedGroups = Object.entries(configGroupCounts)
          .filter(([key, count]) => Number(count || 0) > 0 && parsedMarks[key] === undefined)
          .map(([key]) => key.replace("|", " / "));
        if (unmarkedGroups.length) {
          setSectionError("configuration", `Enter marks for every selected question group: ${unmarkedGroups.join(", ")}.`);
          return;
        }
      }
      selectionRules.marks_by_group = parsedMarks;
    }

    selectionRules.mandatory_questions_enabled = Boolean(
      examConfig.randomize_questions && selectionRules.mandatory_questions_enabled
    );
    delete selectionRules.mandatory_question_type;
    delete selectionRules.mandatory_question_difficulty;
    delete selectionRules.mandatory_question_marks;

    if (useConfigGroupCounts) {
      const parsed = Object.fromEntries(
        Object.entries(configGroupCounts).map(([key, value]) => [key, Number(value || 0)])
      ) as Record<string, number>;
      if (Object.values(parsed).some((value) => !Number.isInteger(value) || value < 0)) {
        setSectionError("configuration", "Question group counts must be non-negative whole numbers.");
        return;
      }
      parsedGroupCounts = parsed;
      if (Object.values(parsed).reduce((sum, value) => sum + value, 0) <= 0) {
        setSectionError("configuration", "Configure at least one question in the type/difficulty groups.");
        return;
      }
      selectionRules.group_counts = parsed;
    } else if (!usesLegacyTypeDifficulty) {
      delete selectionRules.group_counts;
    }
    if (Object.keys(parsedQuestionTimes).length) selectionRules.question_time_limits = parsedQuestionTimes;

    const totalQuestionCount = parsedGroupCounts
      ? Object.values(parsedGroupCounts).reduce((sum, value) => sum + value, 0)
      : Number(examConfig.total_questions);
    if (!Number.isInteger(totalQuestionCount) || totalQuestionCount <= 0) {
      setSectionError("configuration", "Total number of questions must be a positive whole number.");
      return;
    }
    if (useConfigOverallTimer && useConfigQuestionTimers && questions.length >= totalQuestionCount) {
      let totalQuestionTimeSeconds = 0;
      if (parsedGroupCounts) {
        for (const [group, count] of Object.entries(parsedGroupCounts)) {
          if (count <= 0) continue;
          const seconds = parsedQuestionTimes[group];
          if (!Number.isInteger(seconds) || seconds < 1 || seconds > 7200) {
            setSectionError("configuration", `Set a valid individual time limit for the ${group.replace("|", " ")} question group.`);
            return;
          }
          totalQuestionTimeSeconds += count * seconds;
        }
      } else {
        const candidateTimes = questions.map((question) => {
          const group = `${question.difficulty}|${question.question_type}`;
          return parsedQuestionTimes[group] ?? question.question_time_limit_seconds ?? null;
        });
        if (candidateTimes.some((seconds) => seconds == null)) {
          setSectionError("configuration", "Set an individual time limit for every question that may appear in the examination.");
          return;
        }
        totalQuestionTimeSeconds = (candidateTimes as number[])
          .sort((a, b) => b - a)
          .slice(0, totalQuestionCount)
          .reduce((sum, seconds) => sum + seconds, 0);
      }

      const overallDurationSeconds = Number(examConfig.duration_minutes) * 60;
      if (totalQuestionTimeSeconds > overallDurationSeconds) {
        setSectionError("configuration", `The total individual question time is ${totalQuestionTimeSeconds} seconds, but the overall examination time is only ${overallDurationSeconds} seconds. Increase the overall time or reduce the question time limits.`);
        return;
      }
    }

    const configurationWithoutSchedule = Object.fromEntries(
      Object.entries(examConfig).filter(([key]) => key !== "start_time" && key !== "end_time")
    );
    setWorkingSection("configuration"); setWorking(true); setSectionError("configuration", ""); setSectionMessage("configuration", "");
    try {
      await request(`/exams/${examId}`, {
        method: "PUT",
        body: JSON.stringify({
          ...configurationWithoutSchedule,
          selection_rules: selectionRules,
          total_marks: totalMarks,
          duration_minutes: useConfigOverallTimer ? (examConfig.duration_minutes == null ? null : Number(examConfig.duration_minutes)) : null,
          total_questions: totalQuestionCount,
        }),
      });
      setSectionMessage("configuration", "Examination configuration updated successfully.");
      await loadAll();
    } catch (err) {
      setSectionError("configuration", err instanceof Error ? err.message : "Unable to update examination configuration.");
    } finally { setWorkingSection(null); setWorking(false); }
  }

  async function saveExamSchedule(event: FormEvent<HTMLFormElement>) {
    clearSectionFeedback("schedule");
    if (!examConfig) return;
    event.preventDefault();
    if (!scheduleDraft.start_time || !scheduleDraft.end_time) {
      setSectionError("schedule", "Enter both the examination opening and closing times.");
      return;
    }

    let startTime: string;
    let endTime: string;
    try {
      startTime = istDateTimeToIso(scheduleDraft.start_time);
      endTime = istDateTimeToIso(scheduleDraft.end_time);
    } catch (err) {
      setSectionError("schedule", err instanceof Error ? err.message : "Enter valid examination times.");
      return;
    }

    const now = Date.now();
    const minimumFutureTime = now + 1000;
    const currentStart = examConfig.start_time ? new Date(istDateTimeToIso(examConfig.start_time)).getTime() : null;
    const currentEnd = examConfig.end_time ? new Date(istDateTimeToIso(examConfig.end_time)).getTime() : null;
    const startLocked = Boolean(examConfig.published_at && currentStart !== null && now >= currentStart);
    if (currentEnd !== null && now >= currentEnd) {
      setSectionError("schedule", "The scheduled end time has been reached. The examination schedule can no longer be changed.");
      return;
    }
    if (startLocked && currentStart !== new Date(startTime).getTime()) {
      setSectionError("schedule", "The scheduled start time is locked because it has already been reached.");
      return;
    }
    if (startLocked ? new Date(endTime).getTime() < minimumFutureTime : (
      new Date(startTime).getTime() < minimumFutureTime || new Date(endTime).getTime() < minimumFutureTime
    )) {
      setSectionError("schedule", startLocked
        ? "The new end time must be at least one second in the future."
        : "Both examination times must be at least one second in the future.");
      return;
    }
    if (new Date(endTime) <= new Date(startTime)) {
      setSectionError("schedule", "The examination closing time must be after its opening time.");
      return;
    }

    setWorkingSection("schedule"); setWorking(true);
    setSectionError("schedule", "");
    setSectionMessage("schedule", "");
    try {
      await request(`/exams/${examId}/schedule`, {
        method: "PATCH",
        body: JSON.stringify({ start_time: startTime, end_time: endTime }),
      });
      setSectionMessage("schedule", "Examination schedule saved.");
      await loadAll();
    } catch (err) {
      setSectionError("schedule", err instanceof Error ? err.message : "Unable to save the examination schedule.");
    } finally {
      setWorkingSection(null); setWorking(false);
    }
  }

  async function saveAllQuestionChanges() {
    clearSectionFeedback("questions");
    if (!examConfig) return;
    const payload: Record<string, unknown> = {};
    if (configMarksMode === "total") {
      const questionMarks = Object.fromEntries(questions.map((question) => [
        String(question.question_id),
        Number(questionSettingsDrafts[question.question_id]?.maximumMarks ?? question.marks),
      ]));
      if (Object.values(questionMarks).some((value) => !Number.isFinite(value) || value <= 0 || Math.round(value * 100) !== value * 100)) {
        setSectionError("questions", "Enter a positive maximum mark with at most two decimal places for every question.");
        return;
      }
      payload.question_marks = questionMarks;
    }
    if (examConfig.negative_marking) {
      const negativeMarks = Object.fromEntries(questions.map((question) => [
        String(question.question_id),
        Number(questionSettingsDrafts[question.question_id]?.negativeMarks ?? question.negative_marks ?? 0),
      ]));
      if (Object.values(negativeMarks).some((value) => !Number.isFinite(value) || value < 0 || Math.round(value * 100) !== value * 100)) {
        setSectionError("questions", "Enter non-negative negative marks with at most two decimal places for every question.");
        return;
      }
      payload.negative_marks_by_question = negativeMarks;
    }
    if (examConfig.randomize_questions && examConfig.selection_rules?.mandatory_questions_enabled) {
      payload.mandatory_status_by_question = Object.fromEntries(
        questions.map((question) => [String(question.question_id), Boolean(question.is_mandatory)])
      );
    }
    if (Object.keys(payload).length === 0) {
      setSectionError("questions", "There are no editable question settings in the current marks mode.");
      return;
    }
    setWorkingSection("questions"); setWorking(true); setSectionError("questions", ""); setSectionMessage("questions", "");
    try {
      await request(`/exams/${examId}/question-marks`, {
        method: "PUT",
        body: JSON.stringify(payload),
      });
      setSectionMessage("questions", "All question changes have been saved together.");
      await loadAll();
    } catch (err) {
      setSectionError("questions", err instanceof Error ? err.message : "Unable to save all question changes.");
    } finally { setWorkingSection(null); setWorking(false); }
  }

  async function generateConfigurationSolution(issueIndex: number) {
    clearSectionFeedback("validation");
    setWorkingSection("questions"); setWorking(true);
    setSectionError("validation", "");
    setSectionMessage("validation", "");
    setConfigurationSolution(null);
    try {
      const data = await request(`/exams/${examId}/configuration-solution`, {
        method: "POST",
        body: JSON.stringify({ issue_index: issueIndex }),
      });
      setConfigurationSolution({
        issueIndex,
        explanation: data.explanation,
        aiReview: data.ai_review && typeof data.ai_review.analysis === "string"
          ? { analysis: data.ai_review.analysis, checks: Array.isArray(data.ai_review.checks) ? data.ai_review.checks : [], available: Boolean(data.ai_review.available) }
          : null,
        changes: Array.isArray(data.changes) ? data.changes : [],
        totalQuestions: Number(data.proposed_configuration?.total_questions),
        totalMarks: data.proposed_configuration?.total_marks == null ? null : Number(data.proposed_configuration.total_marks),
        selectionRules: data.proposed_configuration?.selection_rules || {},
      });
    } catch (err) {
      setSectionError("validation", err instanceof Error ? err.message : "Unable to generate a configuration solution.");
    } finally {
      setWorkingSection(null); setWorking(false);
    }
  }

  async function applyConfigurationSolution() {
    clearSectionFeedback("validation");
    if (!examConfig || !configurationSolution) return;
    setWorkingSection("questions"); setWorking(true);
    setSectionError("validation", "");
    setSectionMessage("validation", "");
    try {
      await request(`/exams/${examId}`, {
        method: "PUT",
        body: JSON.stringify({
          ...examConfig,
          total_questions: configurationSolution.totalQuestions,
          selection_rules: retainSupportedSelectionRules(configurationSolution.selectionRules),
          total_marks: configurationSolution.totalMarks ?? examConfig.total_marks ?? null,
          duration_minutes: examConfig.duration_minutes == null ? null : Number(examConfig.duration_minutes),
        }),
      });
      setConfigurationSolution(null);
      setValidationResult(null);
      await loadAll();
      const validation = await request(`/exams/${examId}/validate-configuration`);
      setValidationResult({
        valid: Boolean(validation.valid),
        message: validation.message || "Paper validation completed.",
        issues: Array.isArray(validation.issues) ? validation.issues : [],
        suggestions: Array.isArray(validation.suggestions) ? validation.suggestions : [],
        solutionIssueIndexes: Array.isArray(validation.solution_issue_indexes) ? validation.solution_issue_indexes : [],
        manualAddSuggestions: Array.isArray(validation.manual_add_suggestions) ? validation.manual_add_suggestions : [],
        assignedStudentCount: Number(validation.assigned_student_count || 0),
        distinctPapersProven: Number(validation.distinct_papers_proven || 0),
        maximumPaperCapacity: Number(validation.maximum_paper_capacity ?? validation.distinct_papers_proven ?? 0),
        distinctPapersRequired: Number(validation.distinct_papers_required || 0),
        paperCapacityShortfall: Number(validation.paper_capacity_shortfall || 0),
        papersPreGenerated: Number(validation.papers_pre_generated || 0),
      });
      setSectionMessage("validation", validation.valid
        ? "The solution was applied and the examination paper now passes validation."
        : "The solution was applied. Additional corrections are still required.");
    } catch (err) {
      setSectionError("validation", err instanceof Error ? err.message : "Unable to apply the configuration solution.");
    } finally {
      setWorkingSection(null); setWorking(false);
    }
  }

  async function validateExamQuestionPaper() {
    clearSectionFeedback("validation");
    setValidationBusy(true);
    try {
      const result = await request(`/exams/${examId}/validate-configuration`);
      setValidationResult({
        valid: Boolean(result.valid),
        message: String(result.message || (result.valid ? "Examination paper validated successfully." : "The examination paper needs corrections.")),
        issues: Array.isArray(result.issues) ? result.issues : [],
        suggestions: Array.isArray(result.suggestions) ? result.suggestions : [],
        solutionIssueIndexes: Array.isArray(result.solution_issue_indexes) ? result.solution_issue_indexes : [],
        manualAddSuggestions: Array.isArray(result.manual_add_suggestions) ? result.manual_add_suggestions : [],
        assignedStudentCount: Number(result.assigned_student_count || 0),
        distinctPapersProven: Number(result.distinct_papers_proven || 0),
        maximumPaperCapacity: result.maximum_paper_capacity == null ? undefined : Number(result.maximum_paper_capacity),
        distinctPapersRequired: Number(result.distinct_papers_required || 0),
        paperCapacityShortfall: Number(result.paper_capacity_shortfall || 0),
        papersPreGenerated: Number(result.papers_pre_generated || 0),
        capacityCalculationError: result.capacity_calculation_error || undefined,
      });
      if (result.valid) {
        setSectionMessage("validation", "Question paper validation passed. You can now publish the examination, provided the schedule and assignments are valid.");
      } else {
        setSectionError("validation", "Question paper validation failed. Review the issues below, correct them, and validate again.");
      }
    } catch (err) {
      setSectionError("validation", err instanceof Error ? err.message : "Unable to validate the examination paper.");
    } finally {
      setValidationBusy(false);
    }
  }

  async function validatePaperConfiguration() {
    clearSectionFeedback("validation");
    setCapacityBusy(true);
    setSectionError("validation", "");
    try {
      const target = Math.max(0, Math.floor(Number(capacityTargetCount) || 0));
      const job = await request(`/exams/${examId}/capacity-calculation`, {
        method: "POST",
        body: JSON.stringify({ target_count: target }),
      });
      setCapacityJob(job);
      setValidationResult((current) => ({
        valid: current?.valid ?? false,
        message: target > 0
          ? `Searching until at least ${target} valid distinct papers are found.`
          : "Searching for the full heuristic capacity. You can pause or stop the calculation.",
        issues: current?.issues || [], suggestions: current?.suggestions || [],
        solutionIssueIndexes: current?.solutionIssueIndexes || [],
        manualAddSuggestions: current?.manualAddSuggestions || [],
        assignedStudentCount: current?.assignedStudentCount || 0,
        distinctPapersProven: 0, maximumPaperCapacity: undefined,
      }));
    } catch (err) {
      setSectionError("validation", err instanceof Error ? err.message : "Unable to start capacity calculation.");
    } finally {
      setCapacityBusy(false);
    }
  }

  async function controlCapacityCalculation(command: "pause" | "resume" | "stop") {
    setCapacityBusy(true);
    try {
      const job = await request(`/exams/${examId}/capacity-calculation/${command}`, { method: "POST" });
      setCapacityJob(job);
    } catch (err) {
      setSectionError("validation", err instanceof Error ? err.message : `Unable to ${command} capacity calculation.`);
    } finally {
      setCapacityBusy(false);
    }
  }

  async function deleteEntireBank() {
    clearSectionFeedback("questions");
    if (!window.confirm("Delete the entire question bank for this examination? Shared source questions and questions used by other exams will be preserved. This cannot be undone.")) return;
    setWorkingSection("questions"); setWorking(true); setSectionError("questions", ""); setSectionMessage("questions", "");
    try {
      await request(`/exams/${examId}/question-bank`, { method: "DELETE" });
      setSectionMessage("questions", "This examination's question bank has been deleted.");
      await loadAll();
    } catch (err) {
      setSectionError("questions", err instanceof Error ? err.message : "Unable to delete the question bank.");
    } finally { setWorkingSection(null); setWorking(false); }
  }

  function updateQuestionSettingsDraft(questionId: number, field: keyof QuestionSettingsDraft, value: string) {
    setQuestionSettingsDrafts((current) => ({
      ...current,
      [questionId]: {
        ...(current[questionId] || { maximumMarks: "", negativeMarks: "0" }),
        [field]: value,
      },
    }));
  }

  async function assignSelectedStudents() {
    clearSectionFeedback("assignments");
    if (!selectedStudents.length) {
      setSectionError("assignments", "Select at least one student.");
      return;
    }
    setWorkingSection("assignments"); setWorking(true); setSectionError("assignments", ""); setSectionMessage("assignments", "");
    try {
      await request(`/exams/${examId}/assignments`, {
        method: "POST",
        body: JSON.stringify({ student_ids: selectedStudents }),
      });
      setSelectedStudents([]);
      setSectionMessage("assignments", "Examination assigned to the selected students.");
      await loadAll();
    } catch (err) {
      setSectionError("assignments", err instanceof Error ? err.message : "Unable to assign students.");
    } finally { setWorkingSection(null); setWorking(false); }
  }

  async function removeAssignment(studentId: number) {
    clearSectionFeedback("assignments");
    if (!window.confirm("Revoke this student's access to the examination? They will no longer be able to open or continue it. Their existing exam records will be kept.")) return;
    setWorkingSection("assignments"); setWorking(true); setSectionError("assignments", ""); setSectionMessage("assignments", "");
    try {
      await request(`/exams/${examId}/assignments/${studentId}`, { method: "DELETE" });
      setSectionMessage("assignments", "Student access to this examination has been revoked.");
      await loadAll();
    } catch (err) {
      setSectionError("assignments", err instanceof Error ? err.message : "Unable to remove assignment.");
    } finally { setWorkingSection(null); setWorking(false); }
  }

  if (examConfig && !examConfig.can_manage) {
    return (
      <main className="min-h-screen bg-slate-950 text-white">
        <header className="border-b border-white/10 bg-slate-900 px-6 py-5">
          <div className="mx-auto flex max-w-7xl items-center justify-between gap-3">
            <div><Link href="/staff/examinations" className="text-2xl font-bold">ExamGuard <span className="text-cyan-400">AI</span></Link><p className="text-sm text-slate-400">View Examination</p></div>
            <Link href="/staff/examinations" className="rounded-lg border border-white/20 px-4 py-2 text-sm">Back to Examinations</Link>
          </div>
        </header>
        <div className="mx-auto max-w-7xl space-y-6 px-6 py-10">
          <section className="rounded-2xl border border-white/10 bg-slate-900 p-6">
            <h1 className="text-3xl font-bold">{examConfig.title}</h1>
            <p className="mt-2 text-slate-400">{examConfig.subject || "No subject"}</p>
            <div className="mt-5 grid gap-3 sm:grid-cols-3">
              <div className="rounded-lg bg-slate-800 p-4"><p className="text-xs text-slate-400">Maximum time</p><p className="mt-1 font-semibold">{examConfig.duration_minutes == null ? "Question timers only" : `${examConfig.duration_minutes} minutes`}</p></div>
              <div className="rounded-lg bg-slate-800 p-4"><p className="text-xs text-slate-400">Questions</p><p className="mt-1 font-semibold">{questions.length}</p></div>
              <div className="rounded-lg bg-slate-800 p-4"><p className="text-xs text-slate-400">Owner</p><p className="mt-1 font-semibold">{examConfig.created_by_name || "Another staff account"}</p><p className="text-xs capitalize text-slate-400">{examConfig.created_by_role || ""}</p></div>
            </div>
            <p className="mt-4 text-sm text-slate-400">This examination belongs to another creator. You can view its questions, but you cannot change its settings or records.</p>
          </section>
          <section className="rounded-2xl border border-white/10 bg-slate-900 p-6">
            <h2 className="text-xl font-semibold">Examination Questions ({questions.length})</h2>
            {questions.map((question) => (
              <article key={question.question_id} className="mt-4 rounded-xl border border-white/10 bg-slate-800/60 p-5">
                <p className="text-xs text-cyan-300">Question {question.question_order} · {question.question_type} · {question.difficulty} · {question.marks} marks</p>
                <p className="mt-3 whitespace-pre-wrap">{question.question_text}</p>
                {question.options?.map((option) => <p key={option.id} className="mt-2 text-sm text-slate-300">{option.option_text}{option.is_correct ? " (Correct answer)" : ""}</p>)}
                {question.expected_answer && <p className="mt-3 text-sm text-slate-400">Expected answer: {question.expected_answer}</p>}
                {question.model_answer_text && <p className="mt-2 text-sm text-slate-400">Model answer: {question.model_answer_text}</p>}
              </article>
            ))}
            {questions.length === 0 && <p className="py-8 text-slate-400">No questions have been added yet.</p>}
          </section>
        </div>
      </main>
    );
  }

  return (
    <main className="min-h-screen bg-slate-950 text-white">
      <header className="border-b border-white/10 bg-slate-900">
        <div className="mx-auto flex max-w-7xl items-center justify-between gap-3 px-4 py-3 sm:px-5">
          <div>
            <Link href={staffRole === "admin" ? "/admin/dashboard" : "/examiner/dashboard"} className="text-2xl font-bold">ExamGuard <span className="text-cyan-400">AI</span></Link>
            <p className="mt-1 text-sm text-slate-400">Examination / Question Bank</p>
          </div>
          <div className="flex flex-wrap gap-2"><Link href="/staff/manage-exams" className="rounded-lg border border-white/20 px-4 py-2 text-sm hover:bg-white/10">← Manage Examination</Link><Link href={staffRole === "admin" ? "/admin/dashboard" : "/examiner/dashboard"} className="rounded-lg border border-white/20 px-4 py-2 text-sm hover:bg-white/10">Dashboard</Link></div>
        </div>
      </header>

      <div className="mx-auto max-w-7xl space-y-4 px-4 py-5 sm:space-y-5 sm:px-5 sm:py-6">
        <div className="flex flex-wrap items-end justify-between gap-4">
          <div>
            <h1 className="text-2xl font-bold">Examination Question Bank</h1>
            <p className="mt-2 text-slate-400">Add new questions, copy questions from earlier banks, set timers, and assign students.</p>
          </div>
          <div className="text-sm text-slate-400">{examConfig?.can_edit ? "Edit examination settings and manage its question bank and students." : "Manage permitted schedule and student access; existing questions and examination settings are locked. You can still add new questions."}</div>
        </div>


        {error && <div role="alert" className="rounded-xl border border-red-500/30 bg-red-500/10 p-3 text-sm text-red-300">{error}</div>}
        {examConfig && (
          <section className={cardClass + " border-cyan-500/20"}>
            <div className="flex flex-wrap items-start justify-between gap-3"><div><h1 className="text-2xl font-bold">{examConfig.title}</h1><p className="mt-1 text-sm text-slate-400">{examConfig.subject || "No subject"}</p></div><span className={"rounded-full border px-3 py-1 text-xs font-semibold " + (examConfig.can_edit ? "border-emerald-500/40 text-emerald-300" : "border-amber-500/40 text-amber-200")}>{examConfig.can_edit ? "Pre-start editing available" : "Restricted management"}</span></div>
            <div className="mt-4 grid gap-3 sm:grid-cols-2 lg:grid-cols-4"><div className="rounded-lg bg-slate-800/70 p-3"><p className="text-xs text-slate-400">Questions in bank</p><p className="mt-1 text-xl font-bold">{questions.length}</p></div><div className="rounded-lg bg-slate-800/70 p-3"><p className="text-xs text-slate-400">Maximum marks per student</p><p className="mt-1 text-xl font-bold">{maximumMarksPerStudent == null ? "Not configured" : maximumMarksPerStudent.toFixed(2)}</p></div><div className="rounded-lg bg-slate-800/70 p-3"><p className="text-xs text-slate-400">Questions per student</p><p className="mt-1 text-xl font-bold">{examConfig.total_questions ?? "—"}</p></div><div className="rounded-lg bg-slate-800/70 p-3"><p className="text-xs text-slate-400">Assigned students</p><p className="mt-1 text-xl font-bold">{assignedStudents.length}</p></div></div>
            <div className="mt-4 overflow-x-auto rounded-lg border border-white/10"><table className="w-full min-w-[560px] text-left text-xs"><thead><tr className="border-b border-white/10 text-slate-400"><th className="p-2">Difficulty / Level</th>{configQuestionTypes.map((type) => <th key={type} className="p-2">{type.replaceAll("_", " ")}</th>)}</tr></thead><tbody>{configDifficulties.map((level) => <tr key={level} className="border-b border-white/5"><th className="p-2 capitalize text-slate-300">{level}</th>{configQuestionTypes.map((type) => { const group = questions.filter((question) => question.difficulty === level && question.question_type === type); return <td key={type} className="p-2">{group.length}</td>; })}</tr>)}</tbody></table></div>
            <div className="mt-3"><p className="text-xs font-semibold text-slate-300">Assigned students</p><p className="mt-1 text-sm text-slate-400">{assignedStudents.length ? assignedStudents.map((student) => student.full_name + (student.is_active ? "" : " (access revoked)")).join(" · ") : "No students assigned yet."}</p></div>
          </section>
        )}
        {activeView === "edit" && examConfig && (
          <section className={cardClass}>
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div>
                <h2 className="text-xl font-semibold">Examination Configuration</h2>
                <p className="mt-1 text-sm text-slate-400">Created by: <span className="font-medium text-slate-200">{examConfig.created_by_name || "Unknown"}</span> {examConfig.created_by_role ? <span className="capitalize">({examConfig.created_by_role})</span> : null}</p>
              </div>
            </div>
            <form onSubmit={updateExamConfiguration} className="mt-3 space-y-3">
              <fieldset disabled={!examConfig.can_edit} className="space-y-3 disabled:opacity-70">
              <ActionProgressBar active={working && workingSection === "configuration"} label="Saving examination configuration" />
              <div className="grid gap-2 sm:grid-cols-2">
                <label className="text-sm text-slate-300">Examination title
                  <input required maxLength={200} value={examConfig.title} onChange={(e) => setExamConfig((v) => v ? { ...v, title: e.target.value } : v)} className={fieldClass} />
                </label>
                <label className="text-sm text-slate-300">Subject
                  <input required maxLength={100} value={examConfig.subject} onChange={(e) => setExamConfig((v) => v ? { ...v, subject: e.target.value } : v)} className={fieldClass} />
                </label>
              </div>
              <section className="rounded-lg border border-white/10 bg-slate-800/60 p-2">
                <h3 className="mb-2 font-semibold text-white">Time Settings</h3>
                <div className="mb-3 flex flex-wrap gap-4 text-sm text-slate-300">
                  <label className="flex items-center gap-2"><input type="checkbox" checked={useConfigOverallTimer} onChange={(e) => setUseConfigOverallTimer(e.target.checked)} />Overall examination timer</label>
                  <label className="flex items-center gap-2"><input type="checkbox" checked={useConfigQuestionTimers} onChange={(e) => setUseConfigQuestionTimers(e.target.checked)} />Individual question timers by type and difficulty</label>
                </div>
                {useConfigOverallTimer && <label className="mb-4 block max-w-md text-sm text-slate-300">Overall examination time (minutes)
                  <input required type="number" min="1" step="1" value={examConfig.duration_minutes == null ? "" : examConfig.duration_minutes} placeholder="Enter total examination time" onChange={(e) => setExamConfig((v) => v ? { ...v, duration_minutes: e.target.value === "" ? null : Number(e.target.value) } : v)} className={fieldClass + " mt-2"} />
                </label>}
                {useConfigQuestionTimers && <div className="mt-5 overflow-x-auto rounded-lg border border-white/10 p-3">
                  <h4 className="mb-2 text-sm font-medium text-slate-200">Question Time Limits</h4>
                  <p className="mb-3 text-xs text-slate-400">Enter question-group time limits in seconds. Every group that can appear in a student paper must have a valid limit when individual timers are enabled.</p>
                  <table className="w-full min-w-[720px] text-left text-xs"><thead><tr className="border-b border-white/10 text-slate-400"><th className="p-2">Difficulty</th>{configQuestionTypes.map((type) => <th key={type} className="p-2">{type}</th>)}</tr></thead><tbody>{configDifficulties.map((level) => <tr key={level} className="border-b border-white/5"><th className="p-2 capitalize">{level}</th>{configQuestionTypes.map((type) => { const key = level + "|" + type; return <td key={key} className="p-2"><input type="number" min="1" max="7200" step="1" value={configQuestionTimeLimits[key] ?? ""} onChange={(e) => setConfigQuestionTimeLimits((current) => ({ ...current, [key]: e.target.value }))} placeholder="Seconds" className="w-20 rounded-lg border border-slate-700 bg-slate-900 px-2 py-2 text-white" /></td>; })}</tr>)}</tbody></table>
                </div>}
              </section>
              <section className="rounded-lg border border-white/10 bg-slate-800/60 p-2">
                <h3 className="mb-2 font-semibold text-white">Marks Settings</h3>
                <div className="grid gap-2 sm:grid-cols-2">
                  <label className="flex items-center gap-2 text-sm text-slate-200"><input type="radio" name="editMarksMode" checked={configMarksMode === "total"} onChange={() => setConfigMarksMode("total")} />Total marks for the complete examination</label>
                  <label className="flex items-center gap-2 text-sm text-slate-200"><input type="radio" name="editMarksMode" checked={configMarksMode === "question_groups"} onChange={() => setConfigMarksMode("question_groups")} />Marks per question by type and difficulty</label>
                  <label className="flex items-center gap-2 text-sm text-slate-200 sm:col-span-2"><input type="radio" name="editMarksMode" checked={configMarksMode === "question_bank"} onChange={() => setConfigMarksMode("question_bank")} />Use marks assigned to individual questions in the question bank</label>
                </div>
                {(configMarksMode === "total" || configMarksMode === "question_bank") && <label className="mt-4 block max-w-md text-sm text-slate-300">Total Marks
                  <input type="number" min="0.01" step="0.01" value={examConfig.total_marks == null ? "" : String(examConfig.total_marks)} onChange={(e) => setExamConfig((v) => v ? { ...v, total_marks: e.target.value === "" ? null : Number(e.target.value) } : v)} className={fieldClass + " mt-2"} />
                </label>}
                {configMarksMode === "question_groups" && <div className="mt-4 overflow-x-auto">
                  <p className="mb-3 text-xs text-slate-400">Set examination-specific marks for each question type and difficulty group. These marks override the marks stored in the question bank for this examination only.</p>
                  <table className="w-full min-w-[720px] text-left text-xs"><thead><tr className="border-b border-white/10 text-slate-400"><th className="p-2">Difficulty</th>{configQuestionTypes.map((type) => <th key={type} className="p-2">{type}</th>)}</tr></thead><tbody>{configDifficulties.map((level) => <tr key={level} className="border-b border-white/5"><th className="p-2 capitalize">{level}</th>{configQuestionTypes.map((type) => { const key = level + "|" + type; return <td key={key} className="p-2"><input type="number" min="0.01" step="0.01" value={configGroupMarks[key] ?? ""} onChange={(e) => setConfigGroupMarks((current) => ({ ...current, [key]: e.target.value }))} placeholder="Marks" className="w-20 rounded-lg border border-slate-700 bg-slate-900 px-2 py-2 text-white" aria-label={level + " " + type + " maximum marks"} /></td>; })}</tr>)}</tbody></table>
                </div>}
                {configMarksMode === "question_bank" && <p className="mt-3 text-xs text-slate-400">The original question-bank marks are used without modification. Enter the exact Total Marks required for every student's paper; the system selects questions whose original marks add up to that total. Individual question marks cannot be edited in this mode.</p>}
              </section>
              <section className="rounded-lg border border-white/10 bg-slate-800/60 p-2">
                <h3 className="mb-2 font-semibold text-white">Examination Settings</h3>
                <div className="grid gap-2 sm:grid-cols-2">
                  <label className="flex items-center gap-2 text-sm text-slate-300 sm:col-span-2"><input type="checkbox" checked={examConfig.randomize_questions} onChange={(e) => setExamConfig((v) => v ? { ...v, randomize_questions: e.target.checked } : v)} />Randomized question selection</label>
                  <div className="sm:col-span-2 rounded-xl border border-cyan-500/20 bg-cyan-500/5 p-4">
                    <h4 className="font-semibold text-white">Mandatory Questions (Optional)</h4>
                    <p className="mt-1 text-xs text-slate-400">Choose only how many questions must appear in every student's paper. Select the specific mandatory questions from this examination's question bank; no type or difficulty restriction is required.</p>
                    <div className="mt-3 max-w-xs">
                      <label className="text-sm text-slate-300">Number of mandatory questions
                        <input type="number" min="0" max={Number(examConfig.total_questions || 0)} step="1" value={String(examConfig.selection_rules?.mandatory_question_count ?? 0)} onChange={(e) => setExamConfig((v) => v ? { ...v, selection_rules: { ...(v.selection_rules || {}), mandatory_question_count: Number(e.target.value || 0), mandatory_questions_enabled: Number(e.target.value || 0) > 0 } } : v)} className={fieldClass + " mt-2"} />
                      </label>
                    </div>
                    {Boolean(examConfig.selection_rules?.mandatory_questions_enabled) && (
                      <p className="mt-3 text-xs font-medium text-cyan-200">
                        {questions.filter((question) => question.is_mandatory).length} of {Number(examConfig.selection_rules?.mandatory_question_count ?? examConfig.total_questions ?? 0)} mandatory questions selected.
                        {questions.filter((question) => question.is_mandatory).length !== Number(examConfig.selection_rules?.mandatory_question_count ?? examConfig.total_questions ?? 0)
                          ? " Select exactly the configured number before publishing."
                          : " The mandatory selection count is satisfied."}
                      </p>
                    )}
                  </div>
                  <p className="text-xs text-slate-400 sm:col-span-2">Question selection respects the configured question count, type/difficulty groups and Total Marks when provided. Randomized papers use different eligible question combinations where available.</p>
                  <label className="flex items-center gap-2 text-sm text-slate-200"><input type="radio" name="editQuestionMode" checked={!useConfigGroupCounts && !usesLegacyTypeDifficulty} onChange={() => { setUseConfigGroupCounts(false); setUsesLegacyTypeDifficulty(false); }} />Select a total number of questions (any type and difficulty)</label>
                  <label className="flex items-center gap-2 text-sm text-slate-200"><input type="radio" name="editQuestionMode" checked={useConfigGroupCounts} onChange={() => { setUseConfigGroupCounts(true); setUsesLegacyTypeDifficulty(false); }} />Select question counts by type and difficulty</label>
                  {!useConfigGroupCounts && <label className="text-sm text-slate-300">Total number of questions
                    <input required type="number" min="1" step="1" value={examConfig.total_questions ?? ""} onChange={(e) => setExamConfig((v) => v ? { ...v, total_questions: e.target.value === "" ? null : Number(e.target.value) } : v)} className={fieldClass + " mt-2"} />
                  </label>}
                  {useConfigGroupCounts && <div className="overflow-x-auto sm:col-span-2">
                    <p className="mb-3 text-xs text-slate-400">Only groups with positive counts are eligible. Each student's paper contains exactly the configured number from each selected group.</p>
                    <table className="w-full min-w-[720px] text-left text-xs"><thead><tr className="border-b border-white/10 text-slate-400"><th className="p-2">Difficulty</th>{configQuestionTypes.map((type) => <th key={type} className="p-2">{type}</th>)}</tr></thead><tbody>{configDifficulties.map((level) => <tr key={level} className="border-b border-white/5"><th className="p-2 capitalize">{level}</th>{configQuestionTypes.map((type) => { const key = level + "|" + type; return <td key={key} className="p-2"><input type="number" min="0" step="1" value={configGroupCounts[key] ?? "0"} onChange={(e) => setConfigGroupCounts((current) => ({ ...current, [key]: e.target.value }))} className="w-20 rounded-lg border border-slate-700 bg-slate-900 px-2 py-2 text-white" aria-label={level + " " + type + " question count"} /></td>; })}</tr>)}</tbody></table>
                    <p className="mt-2 text-xs text-cyan-300">Configured group total: {Object.values(configGroupCounts).reduce((sum, value) => sum + (Number(value) || 0), 0)}</p>
                  </div>}
                  {usesLegacyTypeDifficulty && <p className="text-xs text-amber-300 sm:col-span-2">This examination uses its existing type/difficulty distribution. It will be preserved when you save.</p>}
                  <label className="flex items-center gap-2 text-sm text-slate-300"><input type="checkbox" checked={examConfig.negative_marking} onChange={(e) => setExamConfig((v) => v ? { ...v, negative_marking: e.target.checked } : v)} />Enable negative marking</label>
                  <label className="flex items-center gap-2 text-sm text-slate-300"><input type="checkbox" checked={examConfig.proctoring_enabled} onChange={(e) => setExamConfig((v) => v ? { ...v, proctoring_enabled: e.target.checked } : v)} />Enable AI-assisted proctoring</label>
                  {examConfig.proctoring_enabled && <>
                    <label className="text-sm text-slate-300">Gaze tracking sensitivity (0–1)
                      <input type="number" min="0" max="1" step="0.05" value={examConfig.gaze_tracking_sensitivity ?? 0.5} onChange={(e) => setExamConfig((v) => v ? { ...v, gaze_tracking_sensitivity: Number(e.target.value) } : v)} className={fieldClass + " mt-2"} />
                    </label>
                    <label className="text-sm text-slate-300">Maximum tab-switch warnings
                      <input type="number" min="0" step="1" value={examConfig.max_tab_switch_warnings ?? 3} onChange={(e) => setExamConfig((v) => v ? { ...v, max_tab_switch_warnings: Number(e.target.value) } : v)} className={fieldClass + " mt-2"} />
                    </label>
                  </>}
                </div>
              </section>
              <button type="submit" disabled={working || !examConfig.can_edit} className="rounded-lg bg-blue-600 px-5 py-2.5 text-sm font-semibold hover:bg-blue-500 disabled:opacity-40">
                Save Examination Configuration
              </button>
                <SectionFeedback {...sectionFeedback.configuration} />
              </fieldset>
            </form>
          </section>
        )}

        {activeView === "edit" && examConfig && (
          <section className={cardClass}>
            <h2 className="text-xl font-semibold">Examination Schedule</h2>
            <p className="mt-1 text-sm text-slate-400">
              You may assign students before or after scheduling. Students cannot see this examination until it is published, and cannot start it until the saved opening time.
            </p>
            <p className="mt-2 text-sm text-cyan-300">
              Current schedule: {examConfig.start_time && examConfig.end_time
                ? `${formatISTDateTime(istDateTimeToIso(examConfig.start_time))} to ${formatISTDateTime(istDateTimeToIso(examConfig.end_time))}`
                : "Not scheduled"}
            </p>
            {(scheduleDraft.start_time !== examConfig.start_time || scheduleDraft.end_time !== examConfig.end_time) && (
              <p className="mt-2 text-xs text-amber-300" role="status">
                Schedule changes are not saved yet. They will be sent to the server only when you click Save Examination Schedule.
              </p>
            )}
            {examConfig.start_time && examConfig.end_time &&
              new Date(istDateTimeToIso(examConfig.end_time)).getTime() <= Date.now() && (
                <div className="mt-3 rounded-lg border border-amber-500/30 bg-amber-500/10 p-3 text-sm text-amber-200">
                  This examination schedule has expired. If no student examination session has been created, you can set a new future opening and closing time below. Save the new schedule before assigning students.
                </div>
              )}
            {examConfig.published_at && examConfig.start_time && new Date(istDateTimeToIso(examConfig.start_time)).getTime() <= Date.now() && examConfig.end_time && new Date(istDateTimeToIso(examConfig.end_time)).getTime() > Date.now() && (
              <p className="mt-2 text-xs text-amber-300">The scheduled start has been reached. The start time is locked; you may adjust only the closing time until the scheduled end.</p>
            )}
            {!examConfig.published_at && examConfig.start_time && new Date(istDateTimeToIso(examConfig.start_time)).getTime() <= Date.now() && examConfig.end_time && new Date(istDateTimeToIso(examConfig.end_time)).getTime() > Date.now() && (
              <p className="mt-2 text-xs text-amber-300">This examination is still unpublished and its opening time has passed. Move both times into the future, save, and then publish it.</p>
            )}
            <p className="mt-2 text-xs text-slate-400">
              Both times must be at least one second in the future whenever a new schedule is set. Once a published examination starts, only its end time can be adjusted before the scheduled end.
            </p>
            <form onSubmit={saveExamSchedule} className="mt-3 grid gap-3 sm:grid-cols-2">
              <div className="sm:col-span-2"><ActionProgressBar active={working && workingSection === "schedule"} label="Saving examination schedule" /></div>
              <label className="text-sm text-slate-300">Opening time (IST)
                <input required type="datetime-local" value={scheduleDraft.start_time} disabled={working || !examConfig.can_manage || Boolean(examConfig.published_at && examConfig.start_time && new Date(istDateTimeToIso(examConfig.start_time)).getTime() <= Date.now()) || Boolean(examConfig.end_time && new Date(istDateTimeToIso(examConfig.end_time)).getTime() <= Date.now())} onChange={(e) => setScheduleDraft((v) => ({ ...v, start_time: e.target.value }))} className={fieldClass + " mt-2 disabled:cursor-not-allowed disabled:opacity-50"} />
              </label>
              <label className="text-sm text-slate-300">Closing time (IST)
                <input required type="datetime-local" value={scheduleDraft.end_time} disabled={working || !examConfig.can_manage || Boolean(examConfig.end_time && new Date(istDateTimeToIso(examConfig.end_time)).getTime() <= Date.now())} onChange={(e) => setScheduleDraft((v) => ({ ...v, end_time: e.target.value }))} className={fieldClass + " mt-2 disabled:cursor-not-allowed disabled:opacity-50"} />
              </label>
              <div className="sm:col-span-2">
                <button type="submit" disabled={working || !examConfig.can_manage || Boolean(examConfig.end_time && new Date(istDateTimeToIso(examConfig.end_time)).getTime() <= Date.now())} className="rounded-lg bg-cyan-600 px-5 py-2.5 text-sm font-semibold hover:bg-cyan-500 disabled:opacity-40">
                  Save Examination Schedule
                </button>
                <SectionFeedback {...sectionFeedback.schedule} />
                {!examConfig.can_manage && <p className="mt-2 text-xs text-slate-500">Only the examination creator can change this schedule.</p>}
              </div>
            </form>
          </section>
        )}

{activeView === "edit" && examConfig && (
          <div className="grid gap-3 lg:grid-cols-2">
            <section className={cardClass}>
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div><h2 className="text-lg font-semibold">Current Question Bank</h2><p className="text-sm text-slate-400">{questions.length} questions</p></div>
                <button type="button" onClick={() => navigateToView("questions")} className="rounded-lg bg-cyan-600 px-4 py-2 text-sm font-semibold text-white hover:bg-cyan-500">View Bank</button>
              </div>
              <div className="mt-3 overflow-x-auto rounded-lg border border-white/10"><table className="w-full min-w-[620px] text-left text-xs"><thead><tr className="border-b border-white/10 text-slate-400"><th className="p-2">Difficulty</th>{["MCQ", "multi_select", "short_answer", "long_answer", "image_upload"].map((type) => <th key={type} className="p-2">{type.replaceAll("_", " ")}</th>)}</tr></thead><tbody>{["easy", "medium", "hard"].map((level) => <tr key={level} className="border-b border-white/5"><th className="p-2 capitalize text-slate-300">{level}</th>{["MCQ", "multi_select", "short_answer", "long_answer", "image_upload"].map((type) => <td key={type} className="p-2 font-semibold tabular-nums">{questions.filter((question) => question.difficulty === level && question.question_type === type).length}</td>)}</tr>)}</tbody></table></div>
              <div className="mt-3 flex flex-wrap gap-3 text-xs text-slate-300"><span>Mandatory: {questions.filter((question) => question.is_mandatory).length}/{Number(examConfig.selection_rules?.mandatory_question_count || 0)}</span><span>Negative marking: {examConfig.negative_marking ? "Enabled" : "Disabled"}</span><span>Negative marks configured: {questions.reduce((sum, question) => sum + Number(question.negative_marks || 0), 0).toFixed(2)}</span></div>
            </section>
            <section className={cardClass}>
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div><h2 className="text-lg font-semibold">Student Assignation History</h2><p className="text-sm text-slate-400">{assignedStudents.length} total records · {assignedStudents.filter((student) => student.is_active).length} active · {assignedStudents.filter((student) => !student.is_active).length} revoked</p></div>
                <button type="button" onClick={() => navigateToView("assignments")} className="rounded-lg bg-cyan-600 px-4 py-2 text-sm font-semibold text-white hover:bg-cyan-500">View History & Manage</button>
              </div>
              <div className="mt-3 grid grid-cols-2 gap-2 text-sm">
                <div className="rounded-lg bg-slate-800/60 p-3"><p className="text-xs text-slate-400">Total active student accounts</p><p className="text-xl font-semibold">{students.length + assignedStudents.filter((student) => student.is_active).length}</p></div>
                <div className="rounded-lg bg-slate-800/60 p-3"><p className="text-xs text-slate-400">Available to assign</p><p className="text-xl font-semibold">{students.length}</p></div>
              </div>
            </section>
          </div>
        )}

        {activeView === "create-question" && examConfig?.can_manage && (
        <section className={cardClass}>
          <div className="flex flex-wrap items-center justify-between gap-3"><h2 className="text-xl font-semibold">Add a New Question</h2><button type="button" onClick={() => navigateToView("edit")} className="rounded-lg border border-white/20 px-4 py-2 text-sm hover:bg-white/5">← Back to Examination Form</button></div>
          <ActionProgressBar active={working && workingSection === "question"} label="Saving new question" />
          {manualAddRemaining > 0 && <div className="rounded-lg border border-cyan-500/30 bg-cyan-500/10 p-3 text-sm text-cyan-100">Suggested correction: add {manualAddRemaining} more question(s) to complete the validation requirement. The selected type and difficulty are prefilled when specified.</div>}
          <form onSubmit={addQuestion} className="mt-3 space-y-3">
            <textarea required value={questionText} onChange={(e) => setQuestionText(e.target.value)} placeholder="Write the question..." rows={2} className={fieldClass} />
            <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
              <label className="text-sm text-slate-300">Question type
                <select value={questionType} onChange={(e) => setQuestionType(e.target.value as QuestionType)} className={fieldClass}>
                  <option value="MCQ">MCQ</option><option value="multi_select">Multiple select</option><option value="short_answer">Short answer</option><option value="long_answer">Long answer</option><option value="image_upload">Image upload</option>
                </select>
              </label>
              <label className="text-sm text-slate-300">Difficulty
                <select value={difficulty} onChange={(e) => setDifficulty(e.target.value as Difficulty)} className={fieldClass}>
                  <option value="easy">Easy</option><option value="medium">Medium</option><option value="hard">Hard</option>
                </select>
              </label>
              <label className="text-sm text-slate-300">Subject
                <input required value={subject} onChange={(e) => setSubject(e.target.value)} className={fieldClass} />
              </label>
              <label className="text-sm text-slate-300">{configMarksMode === "question_groups" ? "Maximum marks (from examination settings)" : "Original question-bank marks"}
                <input required type="number" min="0.01" step="0.01"
                  value={configMarksMode === "question_groups" ? String(configGroupMarks[difficulty + "|" + questionType] || "") : marks}
                  onChange={(e) => setMarks(e.target.value)}
                  disabled={configMarksMode === "question_groups"}
                  className={fieldClass + " disabled:cursor-not-allowed disabled:opacity-50"} />
              </label>
              <label className="text-sm text-slate-300">Negative marks
                <input type="number" min="0" step="0.01" value={examConfig?.negative_marking ? negativeMarks : "0"} onChange={(e) => setNegativeMarks(e.target.value)} disabled={!examConfig?.negative_marking} className={fieldClass + " disabled:cursor-not-allowed disabled:opacity-50"} />
                {!examConfig?.negative_marking && <span className="mt-1 block text-xs text-slate-500">Enable negative marking in Examination Settings to use this field.</span>}
              </label>
            </div>
            {(questionType === "MCQ" || questionType === "multi_select") && (
              <div className="grid gap-2 sm:grid-cols-2">
                {options.map((option, index) => (
                  <div key={index} className="rounded-lg border border-white/10 bg-slate-800/60 p-2">
                    <input value={option} onChange={(e) => setOptions((old) => old.map((v, i) => i === index ? e.target.value : v))} placeholder={`Option ${index + 1}`} className={fieldClass} />
                    <label className="mt-2 flex items-center gap-2 text-xs text-slate-300">
                      <input type={questionType === "MCQ" ? "radio" : "checkbox"} name="correct-option" checked={questionType === "MCQ" ? correctOption === String(index) : correctOptions.includes(index)} onChange={() => questionType === "MCQ" ? setCorrectOption(String(index)) : toggleCorrect(index)} />
                      Correct answer
                    </label>
                  </div>
                ))}
              </div>
            )}
            <div className="grid gap-2 sm:grid-cols-2">
              <label className="text-sm text-slate-300">Expected answer
                <textarea value={expectedAnswer} onChange={(e) => setExpectedAnswer(e.target.value)} rows={2} className={fieldClass} />
              </label>
              <label className="text-sm text-slate-300">Model answer
                <textarea value={modelAnswer} onChange={(e) => setModelAnswer(e.target.value)} rows={2} className={fieldClass} />
              </label>
            </div>
            <label className="block text-sm text-slate-300">Tags (separate with commas)
              <input value={tags} onChange={(e) => setTags(e.target.value)} placeholder="Example: algebra, equations, practice" className={fieldClass + " mt-2"} />
            </label>
            <label className="block text-sm text-slate-300">Optional question prompt image
              <input type="file" accept="image/png,image/jpeg,image/webp,image/tiff,image/bmp" onChange={(e) => setPromptImage(e.target.files?.[0] || null)} className="mt-2 block w-full text-sm text-slate-300" />
            </label>
            <button disabled={working} className="rounded-lg bg-cyan-600 px-5 py-2.5 font-semibold hover:bg-cyan-500 disabled:opacity-50">{working ? "Saving..." : "Add Question"}</button>
            <SectionFeedback {...sectionFeedback.question} />
          </form>
        </section>

        )}

{activeView === "questions" && (
        <section className={cardClass}>
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <div className="flex flex-wrap items-center justify-between gap-3"><h2 className="text-xl font-semibold">Current Question Bank</h2><button type="button" onClick={() => navigateToView("edit")} className="rounded-lg border border-white/20 px-4 py-2 text-sm hover:bg-white/5">← Back to Examination Form</button></div>
              {examConfig?.randomize_questions && <div className="mt-3 grid gap-2 sm:grid-cols-3"><div className="rounded-lg border border-white/10 bg-slate-800/60 p-3"><span className="block text-xs text-slate-400">Generated papers</span><strong className="text-xl">{paperPoolCounts.generated}</strong></div><div className="rounded-lg border border-white/10 bg-slate-800/60 p-3"><span className="block text-xs text-slate-400">Allocated papers</span><strong className="text-xl">{paperPoolCounts.allocated}</strong></div><div className="rounded-lg border border-white/10 bg-slate-800/60 p-3"><span className="block text-xs text-slate-400">Remaining papers</span><strong className="text-xl">{paperPoolCounts.remaining}</strong></div></div>}
              <ActionProgressBar active={working && workingSection === "questions"} label="Saving question bank changes" />
              <p className="mt-1 text-sm text-slate-400">{questions.length} question(s). Edit question marks, penalties, and mandatory selections, then save all pending changes together.</p>
              {examConfig?.randomize_questions && Boolean(examConfig?.selection_rules?.mandatory_questions_enabled) && <p className="mt-2 text-xs text-cyan-200">{questions.filter((question) => question.is_mandatory).length} mandatory question(s) selected. These exact questions will appear in every student's paper; other questions are randomised.</p>}
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <button type="button" onClick={() => navigateToView("create-question")} disabled={!examConfig?.can_manage} className="rounded-lg bg-cyan-600 px-3 py-2 text-xs font-semibold text-white disabled:opacity-40">+ New Question</button><Link href={"/examiner/exams/" + examId + "/select-question-bank"} aria-disabled={!examConfig?.can_manage} className={"rounded-lg bg-violet-600 px-3 py-2 text-xs font-semibold text-white " + (!examConfig?.can_manage ? "pointer-events-none opacity-40" : "")}>+ Select from Question Banks</Link><Link href={"/examiner/exams/" + examId + "/question-sources"} aria-disabled={!examConfig?.can_manage} className={"rounded-lg border border-cyan-500/40 px-3 py-2 text-xs font-semibold text-cyan-300 " + (!examConfig?.can_manage ? "pointer-events-none opacity-40" : "")}>+ Add PDF Questions</Link><button type="button" onClick={deleteEntireBank} disabled={working || !examConfig?.can_edit} className="rounded-lg border border-red-500/50 px-3 py-2 text-xs text-red-300 disabled:opacity-40">Delete Bank</button><button type="button" onClick={() => void saveAllQuestionChanges()} disabled={working || questionMarksLocked || !examConfig?.can_edit || questions.length === 0} className="rounded-lg bg-cyan-600 px-4 py-2 text-xs font-semibold text-white disabled:opacity-40">{working ? "Saving Changes..." : "Save Question Changes"}</button>
              <SectionFeedback {...sectionFeedback.questions} />
              <select value={filterType} onChange={(e) => setFilterType(e.target.value)} className={fieldClass + " w-auto"}><option value="all">All types</option><option value="MCQ">MCQ</option><option value="multi_select">Multiple select</option><option value="short_answer">Short answer</option><option value="long_answer">Long answer</option><option value="image_upload">Image upload</option></select>
              <select value={filterDifficulty} onChange={(e) => setFilterDifficulty(e.target.value)} className={fieldClass + " w-auto"}><option value="all">All levels</option><option value="easy">Easy</option><option value="medium">Medium</option><option value="hard">Hard</option></select>
            </div>
          </div>
          {loading ? <p className="py-8 text-slate-400">Loading bank...</p> : filteredQuestions.length === 0 ? <p className="py-8 text-slate-400">No questions match this filter.</p> : (
            <div className="mt-2 space-y-2">
              {filteredQuestions.map((question) => (
                <article key={question.question_id} className="rounded-lg border border-white/10 bg-slate-800/50 p-3">
                  <div className="flex flex-wrap items-start justify-between gap-3">
                    <div className="min-w-0 flex-1">
                      <p className="text-xs text-cyan-300">Q{question.question_order} · {question.question_type} · {question.difficulty} · {question.marks} marks</p>
                      <p className="mt-2 whitespace-pre-wrap">{question.question_text}</p>
                      {question.tags && question.tags.length > 0 && <p className="mt-2 text-xs text-slate-400">Tags: {question.tags.join(", ")}</p>}
                      {question.options && question.options.length > 0 && (
                        <ul className="mt-3 space-y-1 text-sm text-slate-300">
                          {question.options.map((option) => (
                            <li key={option.id}>• {option.option_text}{option.is_correct ? " (Correct answer)" : ""}</li>
                          ))}
                        </ul>
                      )}
                      {question.expected_answer && <p className="mt-3 text-sm text-slate-400">Expected answer: {question.expected_answer}</p>}
                      {question.model_answer_text && <p className="mt-2 text-sm text-slate-400">Model answer: {question.model_answer_text}</p>}
                      {question.question_image_available && <p className="mt-2 text-xs text-cyan-300">Question prompt image attached</p>}
                    </div>
                    <button onClick={() => removeQuestion(question.question_id)} disabled={working || !examConfig?.can_edit} className="rounded-lg border border-red-500/40 px-3 py-1.5 text-xs text-red-300 hover:bg-red-500/10 disabled:opacity-40">Remove from Bank</button>
                  </div>
                  <div className="mt-3 flex flex-wrap items-center gap-2">
                    {examConfig?.randomize_questions && Boolean(examConfig?.selection_rules?.mandatory_questions_enabled) && (
                      <label className="flex items-center gap-2 text-xs font-semibold text-cyan-200">
                        <input type="checkbox" checked={Boolean(question.is_mandatory)} onChange={(event) => toggleMandatoryQuestion(question.question_id, event.target.checked)} disabled={working || !examConfig?.can_edit || (!question.is_mandatory && questions.filter((item) => item.is_mandatory).length >= Number(examConfig?.selection_rules?.mandatory_question_count ?? examConfig?.total_questions ?? 0))} />
                        {question.is_mandatory ? "Mandatory — included in every student's paper" : "Include in every student's paper"}
                      </label>
                    )}
                    <label className="text-xs text-slate-400">
                      {configMarksMode === "total" ? "Maximum marks for this question" : "Maximum marks (controlled by examination settings)"}
                      <input type="number" min="0.01" step="0.01"
                        value={configMarksMode === "question_groups"
                          ? String(questionMarksByGroup[question.difficulty + "|" + question.question_type] ?? question.marks)
                          : configMarksMode === "question_bank"
                            ? String(question.marks)
                            : questionSettingsDrafts[question.question_id]?.maximumMarks ?? String(question.marks)}
                        onChange={(e) => updateQuestionSettingsDraft(question.question_id, "maximumMarks", e.target.value)}
                        disabled={working || !examConfig?.can_edit || configMarksMode !== "total" || questionMarksLocked}
                        className="ml-2 w-28 rounded-lg border border-slate-700 bg-slate-900 px-2 py-1.5 text-sm text-white disabled:cursor-not-allowed disabled:opacity-50" />
                    </label>
                    <label className="text-xs text-slate-400">Negative marks for a wrong answer
                      <input type="number" min="0" step="0.01"
                        value={examConfig?.negative_marking ? questionSettingsDrafts[question.question_id]?.negativeMarks ?? String(question.negative_marks ?? 0) : "0"}
                        onChange={(e) => updateQuestionSettingsDraft(question.question_id, "negativeMarks", e.target.value)}
                        disabled={working || !examConfig?.can_edit || !examConfig?.negative_marking}
                        className="ml-2 w-28 rounded-lg border border-slate-700 bg-slate-900 px-2 py-1.5 text-sm text-white disabled:cursor-not-allowed disabled:opacity-50" />
                    </label>
                  </div>
                </article>
              ))}
            </div>
          )}
        </section>

        )}

{activeView === "edit" && (
        <section className={cardClass}>
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <h2 className="text-xl font-semibold">Validate Examination Paper</h2>
              <p className="mt-1 text-sm text-slate-400">Check that the bank has enough questions for every configured type/difficulty group and that marks are consistent.</p>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <label className="text-xs text-slate-300">Stop after this many valid papers (0 = full search)</label>
              <input type="number" min="0" max="100000" value={capacityTargetCount} onChange={(event) => setCapacityTargetCount(event.target.value)} className="w-24 rounded-lg border border-white/20 bg-slate-900 px-2 py-2 text-sm text-white" />
              {examConfig?.can_manage && <button type="button" onClick={validateExamQuestionPaper} disabled={working || validationBusy || capacityBusy || ["queued", "running", "paused"].includes(capacityJob?.status || "")} className="inline-flex items-center gap-2 rounded-lg bg-emerald-600 px-4 py-2 text-sm font-semibold text-white hover:bg-emerald-500 disabled:cursor-not-allowed disabled:opacity-60">{validationBusy && <span aria-hidden="true" className="h-4 w-4 animate-spin rounded-full border-2 border-white/40 border-t-white" />}{validationBusy ? "Validating..." : "Validate Question Paper"}</button>}
              <button onClick={validatePaperConfiguration} disabled={working || capacityBusy || ["queued", "running", "paused"].includes(capacityJob?.status || "")} className="rounded-lg border border-cyan-500/40 px-4 py-2 text-sm text-cyan-300 hover:bg-cyan-500/10 disabled:opacity-50">Start Capacity Count</button>
              {capacityJob?.status === "running" && <button type="button" onClick={() => void controlCapacityCalculation("pause")} disabled={capacityBusy} className="rounded-lg border border-amber-500/40 px-4 py-2 text-sm text-amber-300 disabled:opacity-50">Pause</button>}
              {capacityJob?.status === "paused" && <button type="button" onClick={() => void controlCapacityCalculation("resume")} disabled={capacityBusy} className="rounded-lg border border-emerald-500/40 px-4 py-2 text-sm text-emerald-300 disabled:opacity-50">Resume</button>}
              {["queued", "running", "paused"].includes(capacityJob?.status || "") && <button type="button" onClick={() => void controlCapacityCalculation("stop")} disabled={capacityBusy} className="rounded-lg border border-rose-500/40 px-4 py-2 text-sm text-rose-300 disabled:opacity-50">Stop</button>}
            </div>
          </div>
          <ActionProgressBar active={["queued", "running", "paused"].includes(capacityJob?.status || "")} label={capacityJob?.status === "paused" ? "Capacity calculation paused" : capacityJob?.status === "queued" ? "Preparing capacity calculation" : "Calculating valid distinct paper capacity"} />
          <SectionFeedback {...sectionFeedback.validation} />
          {capacityJob && <div className="mt-3 rounded-lg border border-white/10 bg-slate-800/60 p-3 text-sm" aria-live="polite">
            <div className="flex flex-wrap items-center justify-between gap-2"><strong>Capacity search: {capacityJob.status.replaceAll("_", " ")}</strong><strong className="text-lg tabular-nums">{capacityJob.found_count || 0} valid papers found</strong></div>
            {capacityJob.target_count ? <p className="mt-1 text-xs text-slate-400">Target: {capacityJob.target_count}</p> : <p className="mt-1 text-xs text-slate-400">Full heuristic search; the result is not a mathematical proof of the global maximum.</p>}
            {capacityJob.error && <p className="mt-2 text-rose-300">{capacityJob.error}</p>}
          </div>}
          {validationResult && (
            <div role={validationResult.valid ? "status" : "alert"} className={`mt-4 rounded-lg border p-4 text-sm ${validationResult.valid ? "border-emerald-500/30 bg-emerald-500/10 text-emerald-300" : "border-amber-500/30 bg-amber-500/10 text-amber-100"}`}>
              <p className="font-semibold">{validationResult.message}</p>
              {validationResult.capacityCalculationError && <p className="mt-2 text-amber-200">Capacity calculation error: {validationResult.capacityCalculationError}</p>}
              <div className="mt-3 grid gap-2 sm:grid-cols-5">
                <div className="rounded-lg bg-slate-800/70 p-3"><span className="block text-xs text-slate-400">Active assigned students</span><strong className="text-lg">{validationResult.assignedStudentCount ?? 0}</strong></div>
                <div className="rounded-lg bg-slate-800/70 p-3"><span className="block text-xs text-slate-400">Maximum distinct random papers</span><strong className="text-lg">{validationResult.maximumPaperCapacity ?? validationResult.distinctPapersProven ?? 0}</strong></div>
                <div className="rounded-lg bg-slate-800/70 p-3"><span className="block text-xs text-slate-400">Papers required for assigned students</span><strong className="text-lg">{validationResult.distinctPapersRequired ?? validationResult.assignedStudentCount ?? 0}</strong></div>
                <div className="rounded-lg bg-slate-800/70 p-3"><span className="block text-xs text-slate-400">Capacity shortfall</span><strong className="text-lg">{validationResult.paperCapacityShortfall ?? 0}</strong></div>
                <div className="rounded-lg bg-slate-800/70 p-3"><span className="block text-xs text-slate-400">Papers saved before publishing</span><strong className="text-lg">{validationResult.papersPreGenerated ?? 0}</strong></div>
              </div>
              {validationResult.issues.length > 0 && <div className="mt-3">
                <h3 className="font-semibold">What needs attention</h3>
                <ul className="mt-2 space-y-2">{validationResult.issues.map((issue, index) => (
                  <li key={index} className="rounded-lg border border-white/10 bg-slate-800/50 p-3">
                    <p>{issue}</p>
                    {validationResult.solutionIssueIndexes.includes(index) && <button type="button" onClick={() => void generateConfigurationSolution(index)} disabled={working} className="mt-2 rounded-lg border border-cyan-500/40 px-3 py-1.5 text-xs font-semibold text-cyan-300 hover:bg-cyan-500/10 disabled:opacity-50">Generate Solution</button>}
                  </li>
                ))}</ul>
              </div>}
              {validationResult.suggestions.length > 0 && <div className="mt-3">
                <h3 className="font-semibold">Suggested improvements</h3>
                <ul className="mt-2 list-disc space-y-1 pl-5">{validationResult.suggestions.map((suggestion, index) => <li key={index}>{suggestion}</li>)}</ul>
              </div>}
              {validationResult.manualAddSuggestions.length > 0 && <div className="mt-3 rounded-lg border border-cyan-500/20 bg-cyan-500/5 p-3">
                <h3 className="font-semibold text-cyan-200">Quick manual correction</h3>
                <p className="mt-1 text-xs text-slate-400">Add the missing questions directly. The question form will guide you through the required number.</p>
                <div className="mt-2 flex flex-wrap gap-2">
                  {validationResult.manualAddSuggestions.map((suggestion, index) => (
                    <button key={index} type="button" onClick={() => navigateToManualAdd(suggestion)} disabled={working || !examConfig?.can_edit} className="rounded-lg border border-cyan-500/40 px-3 py-2 text-xs font-semibold text-cyan-200 hover:bg-cyan-500/10 disabled:opacity-50">
                      {suggestion.label || `Add ${suggestion.missing_count} question(s)`}
                    </button>
                  ))}
                </div>
              </div>}
              {!validationResult.valid && <p className="mt-3 text-xs text-amber-200/80">Generating a solution does not change your examination. Review the proposed changes and choose Apply Solution to save them.</p>}
            </div>
          )}
          {configurationSolution && (
            <div className="mt-4 rounded-lg border border-cyan-500/30 bg-cyan-500/5 p-4 text-sm">
              <h3 className="font-semibold text-cyan-200">System-generated solution preview</h3>
              <p className="mt-2 text-slate-300">{configurationSolution.explanation}</p>
              {configurationSolution.aiReview && (
                <div className="mt-3 rounded-lg border border-cyan-500/20 bg-cyan-500/5 p-3">
                  <h4 className="text-sm font-semibold text-cyan-200">AI review</h4>
                  <p className="mt-1 text-sm text-slate-300">{configurationSolution.aiReview.analysis}</p>
                  {configurationSolution.aiReview.checks.length > 0 && (
                    <ul className="mt-2 list-disc space-y-1 pl-5 text-xs text-slate-400">
                      {configurationSolution.aiReview.checks.map((check, index) => <li key={index}>{check}</li>)}
                    </ul>
                  )}
                </div>
              )}
              <ul className="mt-3 list-disc space-y-1 pl-5 text-slate-200">
                {configurationSolution.changes.map((change, index) => <li key={index}>{change}</li>)}
              </ul>
              <p className="mt-3 text-xs text-slate-400">No changes have been saved yet. Changing question counts can also change the paper maximum marks. Review the updated marks after applying, then validate again.</p>
              <div className="mt-4 flex flex-wrap gap-2">
                <button type="button" onClick={() => void applyConfigurationSolution()} disabled={working || !examConfig?.can_edit} className="rounded-lg bg-cyan-600 px-4 py-2 font-semibold text-white hover:bg-cyan-500 disabled:opacity-50">{working ? "Applying..." : "Apply Solution"}</button>
                <button type="button" onClick={() => setConfigurationSolution(null)} disabled={working} className="rounded-lg border border-white/20 px-4 py-2 text-slate-200 hover:bg-white/5 disabled:opacity-50">Cancel</button>
              </div>
            </div>
          )}
        </section>

        )}

{activeView === "assignments" && (
        <section className={cardClass}>
          <div className="flex flex-wrap items-center justify-between gap-3"><h2 className="text-xl font-semibold">Student Assignation History & Management</h2><button type="button" onClick={() => navigateToView("edit")} className="rounded-lg border border-white/20 px-4 py-2 text-sm hover:bg-white/5">← Back to Examination Form</button></div>
          <ActionProgressBar active={working && workingSection === "assignments"} label="Saving student assignments" />
          {examConfig?.randomize_questions && <div className="mt-3 grid gap-2 sm:grid-cols-2 xl:grid-cols-5"><div className="rounded-lg border border-white/10 bg-slate-800/60 p-3"><span className="block text-xs text-slate-400">Maximum distinct paper capacity</span><strong className="text-xl">{validationResult?.maximumPaperCapacity ?? validationResult?.distinctPapersProven ?? (validationResult?.capacityCalculationError ? "Unavailable" : "Calculating...")}</strong></div><div className="rounded-lg border border-white/10 bg-slate-800/60 p-3"><span className="block text-xs text-slate-400">Active assigned students</span><strong className="text-xl">{validationResult?.assignedStudentCount ?? assignedStudents.filter((student) => student.is_active).length}</strong></div><div className="rounded-lg border border-white/10 bg-slate-800/60 p-3"><span className="block text-xs text-slate-400">Generated papers</span><strong className="text-xl">{paperPoolCounts.generated}</strong></div><div className="rounded-lg border border-white/10 bg-slate-800/60 p-3"><span className="block text-xs text-slate-400">Allocated papers</span><strong className="text-xl">{paperPoolCounts.allocated}</strong></div><div className="rounded-lg border border-white/10 bg-slate-800/60 p-3"><span className="block text-xs text-slate-400">Remaining papers</span><strong className="text-xl">{paperPoolCounts.remaining}</strong></div></div>}
          <p className="mt-1 text-sm text-slate-400">Assign students at any time before the scheduled closing time. If no schedule has been set, you can assign students first and schedule the examination later. Assigned students will not see it until publication.</p>
          <div className="mt-3 grid gap-2 md:grid-cols-2">
            {students.map((student) => (
              <label key={student.id} className="flex items-center gap-3 rounded-lg bg-slate-800/60 p-3 text-sm">
                <input type="checkbox" checked={selectedStudents.includes(student.id)} onChange={() => toggleStudent(student.id)} disabled={!examConfig?.can_manage || Boolean(examConfig?.end_time && new Date(istDateTimeToIso(examConfig.end_time)).getTime() <= Date.now())} />
                <span>{student.full_name}<span className="block text-xs text-slate-400">{student.email}</span></span>
              </label>
            ))}
          </div>
          {students.length === 0 && <p className="py-5 text-sm text-slate-400">No active Student accounts are available.</p>}
          <button onClick={assignSelectedStudents} disabled={working || !examConfig?.can_manage || Boolean(examConfig?.end_time && new Date(istDateTimeToIso(examConfig.end_time)).getTime() <= Date.now()) || selectedStudents.length === 0} className="mt-4 rounded-lg bg-cyan-600 px-5 py-2.5 font-semibold hover:bg-cyan-500 disabled:opacity-50">Save Assignment Changes ({selectedStudents.length})</button>
           <SectionFeedback {...sectionFeedback.assignments} />
          <div className="mt-4 border-t border-white/10 pt-4">
            <h3 className="font-semibold">Student Assignment History ({assignedStudents.length})</h3>
            <p className="mt-1 text-xs text-slate-400">This list also shows students whose access was revoked, so examination history remains visible. Access can be revoked until the schedule ends; a started student's paper is retained.</p>
            <div className="mt-2 space-y-2">
              {assignedStudents.map((student) => (
                <div key={student.student_id} className="flex flex-wrap items-center justify-between gap-3 rounded-lg bg-slate-800/50 p-3 text-sm">
                  <span>
                    {student.full_name}
                    <span className="ml-2 text-xs text-slate-400">{student.email}</span>
                    <span className={student.is_active ? "ml-2 text-xs text-emerald-300" : "ml-2 text-xs text-amber-300"}>
                      {student.is_active ? "Access active" : "Access revoked"}
                    </span>
                    {student.session_status && <span className="ml-2 text-xs text-slate-400">Exam session: {student.session_status.replaceAll("_", " ")}</span>}
                  </span>
                  {student.is_active && (
                    <button onClick={() => removeAssignment(student.student_id)} disabled={working || Boolean(examConfig?.end_time && new Date(istDateTimeToIso(examConfig.end_time)).getTime() <= Date.now())} className="text-xs text-red-300 hover:underline disabled:opacity-40">Revoke Access</button>
                  )}
                </div>
              ))}
              {assignedStudents.length === 0 && <p className="text-sm text-slate-400">No students have been assigned yet.</p>}
            </div>
          </div>
        </section>
        )}

      </div>
    </main>
  );
}
