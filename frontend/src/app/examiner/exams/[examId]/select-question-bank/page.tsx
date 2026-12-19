"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";

const API_URL = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

type Bank = {
  id: number;
  name: string;
  subject?: string | null;
  question_count: number;
  question_types: Record<string, number>;
  created_by: number;
  created_by_name: string;
  created_by_role: string;
};
type Question = {
  id: number;
  source_question_id?: number | null;
  question_text: string;
  question_type: string;
  difficulty: string;
  subject?: string | null;
  marks: number;
  options: { id: number; option_text: string; is_correct: boolean }[];
};
type CurrentExamQuestion = { question_id: number; source_question_id?: number | null };
type Exam = {
  title: string;
  subject?: string | null;
  total_questions: number;
  can_edit: boolean;
  can_manage?: boolean;
  current_question_count?: number;
  selection_rules?: Record<string, unknown> | null;
};

export default function SelectBankForExamPage() {
  const { examId } = useParams<{ examId: string }>();
  const router = useRouter();
  const [banks, setBanks] = useState<Bank[]>([]);
  const [currentUserId, setCurrentUserId] = useState<number | null>(null);
  const [ownerFilter, setOwnerFilter] = useState<"mine" | "others">("mine");
  const [exam, setExam] = useState<Exam | null>(null);
  const [dashboardHref, setDashboardHref] = useState("/examiner/dashboard");
  const [activeBankId, setActiveBankId] = useState<number | null>(null);
  const [questions, setQuestions] = useState<Question[]>([]);
  const [selected, setSelected] = useState<number[]>([]);
  const [selectedSourceIds, setSelectedSourceIds] = useState<number[]>([]);
  const [alreadySelectedIds, setAlreadySelectedIds] = useState<number[]>([]);
  const [search, setSearch] = useState("");
  const [sortBy, setSortBy] = useState("newest");
  const [error, setError] = useState("");
  const [working, setWorking] = useState(false);
  const [loadingQuestions, setLoadingQuestions] = useState(false);

  const getHeaders = useCallback(() => {
    const token = localStorage.getItem("examguard_access_token");
    if (!token) {
      router.replace("/login");
      return null;
    }
    return { Authorization: "Bearer " + token, "Content-Type": "application/json" };
  }, [router]);

  useEffect(() => {
    const headers = getHeaders();
    if (!headers) return;
    Promise.all([
      fetch(API_URL + "/question-banks/browse", { headers, cache: "no-store" }),
      fetch(API_URL + "/exams/" + examId, { headers, cache: "no-store" }),
      fetch(API_URL + "/users/me", { headers, cache: "no-store" }),
      fetch(API_URL + "/exams/" + examId + "/questions", { headers, cache: "no-store" }),
    ]).then(async ([banksResponse, examResponse, profileResponse, currentQuestionsResponse]) => {
      const bankData = await banksResponse.json().catch(() => []);
      const examData = await examResponse.json().catch(() => ({}));
      const profile = await profileResponse.json().catch(() => ({}));
      const currentQuestions = await currentQuestionsResponse.json().catch(() => ({}));
      if (profileResponse.ok) {
        setCurrentUserId(Number(profile.id));
        if (profile.role === "admin") setDashboardHref("/admin/dashboard");
      }
      if (!banksResponse.ok || !examResponse.ok) {
        throw new Error(bankData.detail || examData.detail || "Unable to load question banks.");
      }
      if (!examData.can_manage) {
        throw new Error("Only the examination creator can add questions to this examination.");
      }
      if (!currentQuestionsResponse.ok) {
        throw new Error(currentQuestions.detail || "Unable to load the current examination question pool.");
      }
      setBanks(Array.isArray(bankData) ? bankData : []);
      const currentExamQuestions: CurrentExamQuestion[] = Array.isArray(currentQuestions.questions) ? currentQuestions.questions : [];
      setAlreadySelectedIds(Array.from(new Set(currentExamQuestions.flatMap((question) => [
        Number(question.question_id),
        ...(question.source_question_id == null ? [] : [Number(question.source_question_id)]),
      ]).filter((id) => Number.isInteger(id) && id > 0))));
      setExam({ ...examData, current_question_count: Number(currentQuestions.total_assigned || 0) });
    }).catch((reason) => setError(reason instanceof Error ? reason.message : "Unable to load question banks."));
  }, [examId, getHeaders]);

  const visibleBanks = useMemo(() => [...banks]
    .filter((bank) => ownerFilter === "mine"
      ? bank.created_by === currentUserId
      : bank.created_by !== currentUserId && bank.created_by_role === "examiner")
    .filter((bank) => [bank.name, bank.subject, bank.created_by_name, bank.created_by_role]
      .some((value) => String(value || "").toLowerCase().includes(search.trim().toLowerCase())))
    .sort((a, b) => {
      if (sortBy === "name") return a.name.localeCompare(b.name);
      if (sortBy === "questions-low") return a.question_count - b.question_count;
      if (sortBy === "questions-high") return b.question_count - a.question_count;
      return b.id - a.id;
    }), [banks, currentUserId, ownerFilter, search, sortBy]);

  async function openBank(bankId: number) {
    setActiveBankId(bankId);
    setQuestions([]);
    setError("");
    const headers = getHeaders();
    if (!headers) return;
    setLoadingQuestions(true);
    try {
      const response = await fetch(API_URL + "/question-banks/" + bankId + "/questions", { headers, cache: "no-store" });
      const data = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(data.detail || "Unable to open this question bank.");
      setQuestions(Array.isArray(data) ? data : []);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Unable to open this question bank.");
    } finally {
      setLoadingQuestions(false);
    }
  }

  function questionSourceId(question: Question) {
    return question.source_question_id ?? question.id;
  }

  function isAlreadySelected(question: Question) {
    const sourceId = questionSourceId(question);
    return alreadySelectedIds.includes(question.id) || alreadySelectedIds.includes(sourceId);
  }

  function isSelectedElsewhereInCurrentSelection(question: Question) {
    const sourceId = questionSourceId(question);
    return selectedSourceIds.includes(sourceId) && !selected.includes(question.id);
  }

  function isQuestionEligible(question: Question) {
    if (!exam) return false;
    if (isAlreadySelected(question) || isSelectedElsewhereInCurrentSelection(question)) return false;
    const rules = exam.selection_rules || {};
    const group = `${question.difficulty.toLowerCase()}|${question.question_type}`;
    const groupCounts = rules.group_counts as Record<string, number> | undefined;
    if (groupCounts) return Number(groupCounts[group] || 0) > 0;
    const requiredDifficulty = rules.difficulty;
    if (typeof requiredDifficulty === "string" && question.difficulty.toLowerCase() !== requiredDifficulty.toLowerCase()) return false;
    const difficultyCounts = rules.difficulty_counts as Record<string, number> | undefined;
    if (difficultyCounts && Number(difficultyCounts[question.difficulty.toLowerCase()] || 0) <= 0) return false;
    const typeCounts = rules.question_type_counts as Record<string, number> | undefined;
    if (typeCounts && Number(typeCounts[question.question_type] || 0) <= 0) return false;
    return true;
  }

  function toggleQuestion(question: Question, checked: boolean) {
    const sourceId = questionSourceId(question);
    if (checked) {
      if (selectedSourceIds.includes(sourceId)) return;
      setSelected((current) => current.includes(question.id) ? current : [...current, question.id]);
      setSelectedSourceIds((current) => current.includes(sourceId) ? current : [...current, sourceId]);
      return;
    }
    setSelected((current) => current.filter((item) => item !== question.id));
    setSelectedSourceIds((current) => current.filter((item) => item !== sourceId));
  }

  async function saveSelection() {
    if (!exam) return;
    // Partial and empty pools are allowed during setup; eligibility is checked before an exam starts.
    setError("");
    setWorking(true);
    try {
      const headers = getHeaders();
      if (!headers) return;
      const response = await fetch(API_URL + "/question-banks/select-for-exam/" + examId, {
        method: "POST",
        headers,
        body: JSON.stringify({ question_ids: selected }),
      });
      const data = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(data.detail?.message || data.detail || "Unable to copy the selected questions.");
      router.push("/examiner/exams/" + examId + "/question-bank");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Unable to copy the selected questions.");
    } finally {
      setWorking(false);
    }
  }

  const activeBank = banks.find((bank) => bank.id === activeBankId);

  return (
    <main className="min-h-screen bg-slate-950 text-white">
      <header className="border-b border-white/10 bg-slate-900 px-6 py-5">
        <div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-3">
          <div>
            <Link href="/staff/examinations" className="text-2xl font-bold">ExamGuard <span className="text-blue-400">AI</span></Link>
            <p className="text-sm text-slate-400">Choose questions for your examination</p>
          </div>
          <div className="flex flex-wrap gap-2">
            <Link href={"/examiner/exams/" + examId + "/question-bank"} className="rounded-lg border border-cyan-500/40 px-4 py-2 text-sm text-cyan-300">← Back to Examination Form</Link>
            <Link href="/staff/question-banks" className="rounded-lg border border-white/20 px-4 py-2 text-sm">Question Banks</Link>
            <Link href="/examiner/question-banks" className="rounded-lg border border-cyan-500/40 px-4 py-2 text-sm text-cyan-300">Manage Question Bank</Link>
            <Link href={dashboardHref} className="rounded-lg border border-white/20 px-4 py-2 text-sm">Dashboard</Link>
          </div>
        </div>
      </header>

      <div className="mx-auto max-w-7xl space-y-6 px-6 py-10">
        <div>
          <h1 className="text-3xl font-bold">Select Questions</h1>
          <p className="mt-2 text-slate-400">{exam?.title || "Loading examination..."}. Open any question bank and select as many individual questions as you need from one or more banks. You may add more questions to the examination pool than the number on each student's paper. Existing examination questions can be selected only once in this examination; the same original bank question remains available for other examinations. When no type or difficulty restriction is configured, every question type and difficulty is eligible.</p>
          {exam && <p className="mt-2 text-sm text-cyan-300">Already in this examination: {exam.current_question_count || 0}. Newly selected: {selected.length}. After adding: {(exam.current_question_count || 0) + selected.length}. {"Each student receives " + exam.total_questions + " questions, selected from the eligible pool according to the examination settings."}</p>}
        </div>
        {error && <p role="alert" className="rounded-lg border border-red-500/30 bg-red-500/10 p-4 text-red-300">{error}</p>}

        <section className="rounded-2xl border border-white/10 bg-slate-900 p-5">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <h2 className="text-xl font-semibold">{ownerFilter === "mine" ? "Question Banks Created by You" : "Question Banks Created by Other Examiners"} ({visibleBanks.length})</h2>
            <div className="flex flex-wrap gap-2">
              <button type="button" onClick={() => { setOwnerFilter("mine"); setActiveBankId(null); }} aria-pressed={ownerFilter === "mine"} className={"rounded-lg border px-3 py-2 text-sm " + (ownerFilter === "mine" ? "border-cyan-400 bg-cyan-500/10 text-cyan-200" : "border-white/15 text-slate-300")}>Created by you</button>
              <button type="button" onClick={() => { setOwnerFilter("others"); setActiveBankId(null); }} aria-pressed={ownerFilter === "others"} className={"rounded-lg border px-3 py-2 text-sm " + (ownerFilter === "others" ? "border-cyan-400 bg-cyan-500/10 text-cyan-200" : "border-white/15 text-slate-300")}>Created by other examiners</button>
            </div>
            <div className="flex flex-wrap gap-2">
              <input type="search" value={search} onChange={(event) => setSearch(event.target.value)} placeholder="Search banks or owner" className="rounded-lg border border-white/15 bg-slate-800 px-3 py-2 text-sm" />
              <select value={sortBy} onChange={(event) => setSortBy(event.target.value)} className="rounded-lg border border-white/15 bg-slate-800 px-3 py-2 text-sm">
                <option value="newest">Newest first</option>
                <option value="name">Name A to Z</option>
                <option value="questions-low">Fewest questions</option>
                <option value="questions-high">Most questions</option>
              </select>
            </div>
          </div>
          <div className="mt-4 grid gap-3 md:grid-cols-2">
            {visibleBanks.map((bank) => (
              <button key={bank.id} type="button" onClick={() => openBank(bank.id)} className={"rounded-xl border p-4 text-left " + (activeBankId === bank.id ? "border-cyan-400 bg-cyan-500/10" : "border-white/10 bg-slate-800/70 hover:bg-slate-800")}>
                <span className="block font-semibold">{bank.name}</span>
                <span className="mt-1 block text-sm text-slate-400">{bank.question_count} questions · {bank.subject || "No subject"}</span>
                <span className="mt-1 block text-xs text-slate-400">Owner: {bank.created_by_name} ({bank.created_by_role})</span>
                <span className="mt-2 block text-xs text-cyan-300">{Object.entries(bank.question_types || {}).map(([type, count]) => type + ": " + count).join(" · ") || "No questions yet"}</span>
              </button>
            ))}
            {visibleBanks.length === 0 && <p className="py-6 text-slate-400">{ownerFilter === "mine" ? "You have not created any question banks yet." : "No question banks from other examiners are available."}</p>}
          </div>
        </section>

        {activeBank && (
          <section className="rounded-2xl border border-white/10 bg-slate-900 p-5">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div><h2 className="text-xl font-semibold">{activeBank.name}</h2><p className="text-sm text-slate-400">Owner: {activeBank.created_by_name} · {questions.length} questions</p></div>
              <button type="button" onClick={() => setActiveBankId(null)} className="rounded-lg border border-white/20 px-3 py-2 text-sm">Close bank</button>
            </div>
            {loadingQuestions ? <p className="py-8 text-center text-slate-400">Loading questions...</p> : questions.length === 0 ? <p className="py-8 text-slate-400">This question bank has no questions yet.</p> : (
              <div className="mt-4 space-y-2">
                {questions.map((question) => {
                  const alreadySelected = isAlreadySelected(question);
                  const selectedElsewhere = isSelectedElsewhereInCurrentSelection(question);
                  const selectedHere = selected.includes(question.id);
                  const eligible = isQuestionEligible(question);
                  return (
                    <label key={question.id} className={"flex items-start gap-3 rounded-lg p-4 " + (eligible || selectedHere ? "bg-slate-800/70" : "bg-slate-900/70 opacity-60")}>
                      <input type="checkbox" checked={alreadySelected || selectedElsewhere || selectedHere} disabled={alreadySelected || selectedElsewhere || (!eligible && !selectedHere)} onChange={(event) => toggleQuestion(question, event.target.checked)} className="mt-1" />
                      <span className="min-w-0 flex-1">
                        <span className="block whitespace-pre-wrap">{question.question_text}</span>
                        <span className="mt-1 block text-xs text-slate-400">{question.question_type} · {question.difficulty}</span>
                        {alreadySelected && <span className="mt-1 block text-xs font-semibold text-emerald-300">Already selected in this examination.</span>}
                        {selectedElsewhere && <span className="mt-1 block text-xs font-semibold text-emerald-300">This original question is already selected from another bank.</span>}
                        {selectedHere && <span className="mt-1 block text-xs font-semibold text-cyan-300">Selected — uncheck to remove.</span>}
                        {!alreadySelected && !selectedElsewhere && !selectedHere && !eligible && <span className="mt-1 block text-xs text-amber-300">Not eligible: this question type/difficulty is not configured for this examination.</span>}
                        {question.options?.map((option) => <span key={option.id} className="mt-1 block text-sm text-slate-400">{option.option_text}</span>)}
                      </span>
                    </label>
                  );
                })}
              </div>
            )}
          </section>
        )}

        <div className="flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-white/10 bg-slate-900 p-5">
          <div className="min-w-0 flex-1">
            <p className="text-sm text-slate-400">Add any number of eligible questions to the examination pool; this pool may be larger than the configured paper size. A question can be added only once to this examination, but its original question-bank entry can be reused in other examinations. When no type/difficulty restriction is configured, all question types and difficulty levels are eligible. When group counts are configured, only groups with a positive count can be added. Source maximum marks and negative marks are not copied. Set examination-specific marks in Question Paper Marks Settings and configure negative marks and timers in the examination question list. Original banks remain unchanged.</p>
            {exam && (exam.current_question_count || 0) + selected.length < exam.total_questions && <p className="mt-2 text-xs text-amber-300">The combined pool is currently below the paper size of {exam.total_questions}. Add more eligible questions before students start.</p>}
          </div>
          <button type="button" disabled={working || !exam} onClick={saveSelection} className="rounded-lg bg-blue-600 px-5 py-3 font-semibold disabled:opacity-50">{working ? "Adding questions..." : "Add selected questions"}</button>
        </div>
      </div>
    </main>
  );
}
