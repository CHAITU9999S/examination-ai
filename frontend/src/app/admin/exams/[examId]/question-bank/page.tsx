"use client";
import { formatISTDateTime } from "@/lib/utils";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import AdminSectionNavigation from "../../../components/AdminSectionNavigation";

const API_URL = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

interface Question {
  question_id: number;
  question_order: number;
  question_text: string;
  question_type: string;
  difficulty: string;
  marks: number;
  tags?: string[];
  expected_answer?: string | null;
  model_answer_text?: string | null;
  question_image_available?: boolean;
  options?: { id: number; option_text: string; is_correct: boolean }[];
  question_time_limit_seconds?: number | null;
}
interface BankData {
  exam_id: number;
  created_by_name?: string | null;
  created_by_role?: string | null;
  total_assigned: number;
  questions: Question[];
}
interface MarksRevision {
  revision_number: number;
  marks_snapshot: Record<string, number>;
  changed_by: number;
  created_at: string;
}

export default function AdminQuestionBankViewPage() {
  const params = useParams<{ examId: string }>();
  const router = useRouter();
  const examId = String(params.examId || "");
  const [bank, setBank] = useState<BankData | null>(null);
  const [marksRevisions, setMarksRevisions] = useState<MarksRevision[]>([]);
  const [marksRevisionsUsed, setMarksRevisionsUsed] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [questionImages, setQuestionImages] = useState<Record<number, string>>({});

  const load = useCallback(async () => {
    setLoading(true);
    setError("");
    const token = localStorage.getItem("examguard_access_token");
    if (!token) { router.replace("/login"); return; }
    const headers = { Authorization: `Bearer ${token}` };
    try {
      const [profileResponse, bankResponse, marksResponse] = await Promise.all([
        fetch(`${API_URL}/users/me`, { headers, cache: "no-store" }),
        fetch(`${API_URL}/exams/${examId}/questions`, { headers, cache: "no-store" }),
        fetch(`${API_URL}/exams/${examId}/question-marks`, { headers, cache: "no-store" }),
      ]);
      if ([profileResponse, bankResponse, marksResponse].some((response) => response.status === 401)) {
        router.replace("/login");
        return;
      }
      const profile = await profileResponse.json().catch(() => ({}));
      const data = await bankResponse.json().catch(() => ({}));
      const marksData = await marksResponse.json().catch(() => ({}));
      if (!profileResponse.ok || !bankResponse.ok || !marksResponse.ok) {
        throw new Error(data.detail || "Unable to load examination question bank.");
      }
      if (profile.role !== "admin") { router.replace("/login"); return; }
      setBank(data);
      setMarksRevisions(Array.isArray(marksData.revisions) ? marksData.revisions : []);
      setMarksRevisionsUsed(Number(marksData.revisions_used || 0));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Unable to load question bank.");
    } finally {
      setLoading(false);
    }
  }, [examId, router]);

  useEffect(() => { void load(); }, [load]);
  useEffect(() => {
    const questions = (bank?.questions || []).filter((question) => question.question_image_available);
    if (!questions.length) { setQuestionImages({}); return; }
    const token = localStorage.getItem("examguard_access_token");
    if (!token) return;
    let cancelled = false;
    const objectUrls: string[] = [];
    async function loadQuestionImages() {
      const entries = await Promise.all(questions.map(async (question) => {
        try {
          const response = await fetch(API_URL + "/questions/" + question.question_id + "/image", { headers: { Authorization: "Bearer " + token }, cache: "no-store" });
          if (!response.ok) return null;
          const url = URL.createObjectURL(await response.blob());
          objectUrls.push(url);
          return [question.question_id, url] as const;
        } catch { return null; }
      }));
      if (!cancelled) {
        const next: Record<number, string> = {};
        entries.forEach((entry) => { if (entry) next[entry[0]] = entry[1]; });
        setQuestionImages(next);
      }
    }
    void loadQuestionImages();
    return () => { cancelled = true; objectUrls.forEach((url) => URL.revokeObjectURL(url)); };
  }, [bank?.questions]);


  return (
    <main className="min-h-screen bg-slate-950 text-white">
      <header className="border-b border-white/10 bg-slate-900">
        <div className="mx-auto flex max-w-7xl items-center justify-between gap-4 px-5 py-5">
          <div>
            <Link href="/admin/exams" className="text-2xl font-bold">ExamGuard <span className="text-blue-400">AI</span></Link>
            <p className="mt-1 text-sm text-slate-400">Administrator / Read-only question bank</p>
          </div>
          <AdminSectionNavigation previousHref={`/admin/exams/${examId}`} previousLabel="Previous Section" dashboardHref="/admin/dashboard" />
        </div>
      </header>
      <div className="mx-auto max-w-6xl space-y-6 px-5 py-8">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h1 className="text-3xl font-bold">Examination Question Bank</h1>
            <p className="mt-2 text-sm text-slate-400">Created by: <span className="font-medium text-slate-200">{bank?.created_by_name || "Unknown"}</span> {bank?.created_by_role ? <span className="capitalize">({bank.created_by_role})</span> : null}</p>
            <p className="mt-2 text-sm text-slate-400">Admin inspection view. Other creators' question banks are read-only.</p>
          </div>

        </div>
        {error && <div role="alert" className="rounded-xl border border-red-500/30 bg-red-500/10 p-4 text-red-300">{error}</div>}
        {loading ? <p className="py-10 text-center text-slate-400">Loading question bank...</p> : (
          <section className="rounded-2xl border border-white/10 bg-slate-900 p-5">
            <h2 className="text-lg font-semibold">{bank?.total_assigned ?? 0} assigned question(s)</h2>
            {!bank?.questions?.length ? <p className="py-8 text-slate-400">No questions are assigned to this examination.</p> : (
              <div className="mt-4 space-y-3">
                {bank.questions.map((question) => (
                  <article key={question.question_id} className="rounded-xl border border-white/10 bg-slate-800/60 p-4">
                    <p className="text-xs text-cyan-300">Question {question.question_order} · {question.question_type} · {question.difficulty} · {question.marks} marks</p>
                    <p className="mt-2 whitespace-pre-wrap">{question.question_text}</p>
                    {question.question_image_available && (questionImages[question.question_id] ? <img src={questionImages[question.question_id]} alt={`Question ${question.question_order} image`} className="mt-3 max-h-80 max-w-full rounded-lg border border-white/10 object-contain" /> : <p className="mt-2 text-xs text-slate-400">Loading question image or image unavailable.</p>)}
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
                    
                  </article>
                ))}
              </div>
            )}
          </section>
        )}
        <section className="rounded-2xl border border-white/10 bg-slate-900 p-5">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <h2 className="text-lg font-semibold">Question Paper Marks History</h2>
            <span className="text-xs text-slate-400">{marksRevisionsUsed}/3 revisions used</span>
          </div>
          {marksRevisions.length === 0 ? (
            <p className="mt-3 text-sm text-slate-400">No question paper marks revisions have been made.</p>
          ) : (
            <div className="mt-3 space-y-2">
              {marksRevisions.map((revision) => (
                <div key={revision.revision_number} className="rounded-lg bg-slate-800/60 p-3 text-xs text-slate-300">
                  <p className="font-semibold">Revision {revision.revision_number}</p>
                  <p className="mt-1 text-slate-500">{formatISTDateTime(revision.created_at)} · Staff account #{revision.changed_by}</p>
                  <p className="mt-2 text-slate-400">{Object.entries(revision.marks_snapshot).map(([key, value]) => `${key.replace("|", " · ")}: ${value} marks`).join(" | ")}</p>
                </div>
              ))}
            </div>
          )}
        </section>
      </div>
    </main>
  );
}
