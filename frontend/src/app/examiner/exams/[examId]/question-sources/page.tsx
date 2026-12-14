"use client";

import { ChangeEvent, useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";

const API_URL = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";
const MAX_PDF_BYTES = 15 * 1024 * 1024;

type PdfBank = {
  id: number;
  name: string;
  original_filename: string;
  size_bytes: number;
  created_at: string;
  created_by: number;
  created_by_name?: string;
};

type SourceMode = "pdf" | "bank" | "both";

function rainbowHueForProgress(percent: number) {
  const stops = [0, 30, 60, 120, 240, 275, 285];
  const position = Math.min(100, Math.max(0, percent)) / 100 * (stops.length - 1);
  const index = Math.min(stops.length - 2, Math.floor(position));
  const fraction = position - index;
  return stops[index] + (stops[index + 1] - stops[index]) * fraction;
}

function formatBytes(bytes: number) {
  if (bytes < 1024) return bytes + " B";
  if (bytes < 1024 * 1024) return (bytes / 1024).toFixed(1) + " KB";
  return (bytes / (1024 * 1024)).toFixed(1) + " MB";
}

export default function ExaminerExamQuestionSourcesPage() {
  const { examId } = useParams<{ examId: string }>();
  const router = useRouter();
  const [examTitle, setExamTitle] = useState("Examination");
  const [pdfs, setPdfs] = useState<PdfBank[]>([]);
  const [currentUserId, setCurrentUserId] = useState<number | null>(null);
  const [ownerFilter, setOwnerFilter] = useState<"mine" | "others">("mine");
  const [selectedIds, setSelectedIds] = useState<number[]>([]);
  const [newFiles, setNewFiles] = useState<File[]>([]);
  const [mode, setMode] = useState<SourceMode>("pdf");
  const [loading, setLoading] = useState(true);
  const [working, setWorking] = useState(false);
  const [generationPercent, setGenerationPercent] = useState(0);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [generationOutcome, setGenerationOutcome] = useState<{
    generated: number;
    expected: number;
    mandatoryShortfall: number;
  } | null>(null);

  const headers = useCallback(() => {
    const token = localStorage.getItem("examguard_access_token");
    if (!token) {
      router.replace("/login");
      return null;
    }
    return { Authorization: "Bearer " + token };
  }, [router]);

  const loadSources = useCallback(async () => {
    const auth = headers();
    if (!auth) return;
    setLoading(true);
    setError("");
    try {
      const [pdfResponse, examResponse, profileResponse] = await Promise.all([
        fetch(API_URL + "/question-banks/pdf/browse", { headers: auth, cache: "no-store" }),
        fetch(API_URL + "/exams/" + examId, { headers: auth, cache: "no-store" }),
        fetch(API_URL + "/users/me", { headers: auth, cache: "no-store" }),
      ]);
      const [pdfData, examData, profile] = await Promise.all([
        pdfResponse.json().catch(() => []),
        examResponse.json().catch(() => ({})),
        profileResponse.json().catch(() => ({})),
      ]);
      if (!pdfResponse.ok) throw new Error(pdfData.detail || "Unable to load the shared PDF library.");
      if (!examResponse.ok) throw new Error(examData.detail || "Unable to load this examination.");
      if (!examData.can_edit) throw new Error("Only the examination creator can choose question sources.");
      setPdfs(Array.isArray(pdfData) ? pdfData : []);
      if (profileResponse.ok) setCurrentUserId(Number(profile.id));
      setExamTitle(examData.title || "Examination");
      const savedMode = examData.selection_rules?.question_source_mode;
      if (savedMode === "pdf" || savedMode === "both" || savedMode === "bank") setMode(savedMode);
      const savedPdfIds = Array.isArray(examData.selection_rules?.pdf_source_ids) ? examData.selection_rules.pdf_source_ids.map(Number).filter((id: number) => Number.isInteger(id) && id > 0) : [];
      const availablePdfIds = new Set((Array.isArray(pdfData) ? pdfData : []).map((pdf: PdfBank) => pdf.id));
      setSelectedIds(savedPdfIds.filter((id: number) => availablePdfIds.has(id)));
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Unable to load question sources.");
    } finally {
      setLoading(false);
    }
  }, [examId, headers]);

  useEffect(() => { void loadSources(); }, [loadSources]);

  useEffect(() => {
    if (!working) return;
    const startedAt = Date.now();
    setGenerationPercent(5);
    const timer = window.setInterval(() => {
      const elapsed = Date.now() - startedAt;
      setGenerationPercent(Math.min(94, Math.round(5 + 89 * (1 - Math.exp(-elapsed / 45000)))));
    }, 250);
    return () => window.clearInterval(timer);
  }, [working]);

  const visiblePdfs = useMemo(() => pdfs.filter((pdf) => ownerFilter === "mine"
    ? pdf.created_by === currentUserId
    : pdf.created_by !== currentUserId), [pdfs, currentUserId, ownerFilter]);

  const selectedFilesSize = useMemo(() => newFiles.reduce((total, file) => total + file.size, 0), [newFiles]);

  function togglePdf(id: number, checked: boolean) {
    setSelectedIds((current) => checked ? [...current, id] : current.filter((value) => value !== id));
  }

  function handleFiles(event: ChangeEvent<HTMLInputElement>) {
    const files = Array.from(event.target.files || []);
    const invalid = files.find((file) => !file.name.toLowerCase().endsWith(".pdf") || (file.type && file.type !== "application/pdf"));
    if (invalid) {
      setError(invalid.name + " is not a PDF file.");
      event.target.value = "";
      return;
    }
    const tooLarge = files.find((file) => file.size <= 0 || file.size > MAX_PDF_BYTES);
    if (tooLarge) {
      setError(tooLarge.name + " must be a non-empty PDF no larger than 15 MB.");
      event.target.value = "";
      return;
    }
    setError("");
    setNewFiles((current) => [...current, ...files]);
    event.target.value = "";
  }

  function removeNewFile(index: number) {
    setNewFiles((current) => current.filter((_, fileIndex) => fileIndex !== index));
  }

  async function continueWithBankOnly() {
    router.push("/examiner/exams/" + examId + "/select-question-bank");
  }

  async function generateFromPdfs() {
    if (selectedIds.length === 0 && newFiles.length === 0) {
      setError("Select at least one uploaded PDF or upload at least one new PDF.");
      return;
    }
    setWorking(true);
    setError("");
    setMessage("");
    setGenerationOutcome(null);
    try {
      const auth = headers();
      if (!auth) return;
      const body = new FormData();
      body.append("pdf_bank_ids", JSON.stringify(selectedIds));
      body.append("source_mode", mode);
      newFiles.forEach((file) => body.append("files", file));
      const response = await fetch(API_URL + "/exams/" + examId + "/generate-from-pdf", {
        method: "POST",
        headers: auth,
        body,
      });
      const data = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(data.detail || "Unable to generate questions from the selected PDFs.");
      setGenerationPercent(100);
      setMessage(data.message || "AI-generated questions were added.");
      if (data.generation_incomplete) {
        setGenerationOutcome({
          generated: Number(data.generated_question_count || 0),
          expected: Number(data.expected_generated_question_count || 0),
          mandatoryShortfall: Number(data.mandatory_question_shortfall || 0),
        });
        setSelectedIds([]);
        setNewFiles([]);
        return;
      }
      if (mode === "both") {
        router.push("/examiner/exams/" + examId + "/select-question-bank");
      } else {
        router.push("/examiner/exams/" + examId + "/question-bank");
      }
    } catch (reason) {
      setGenerationPercent(0);
      setError(reason instanceof Error ? reason.message : "Unable to generate questions from PDFs.");
    } finally {
      setWorking(false);
    }
  }

  return (
    <main className="min-h-screen bg-slate-950 text-white">
      <header className="border-b border-white/10 bg-slate-900">
        <div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-3 px-5 py-5">
          <div>
            <Link href="/examiner/dashboard" className="text-2xl font-bold">ExamGuard <span className="text-blue-400">AI</span></Link>
            <p className="mt-1 text-sm text-slate-400">Examination / Question Sources</p>
          </div>
          <div className="flex gap-2">
            <Link href={"/examiner/exams/" + examId + "/question-bank"} className="rounded-lg border border-cyan-500/40 px-4 py-2 text-sm text-cyan-300">← Back to Examination Form</Link>
            <Link href="/examiner/question-banks" className="rounded-lg border border-white/20 px-4 py-2 text-sm">My Question Banks</Link>
            <Link href="/staff/manage-exams" className="rounded-lg border border-white/20 px-4 py-2 text-sm">My Examinations</Link>
          </div>
        </div>
      </header>

      <div className="mx-auto max-w-5xl space-y-6 px-5 py-10">
        <div>
          <h1 className="text-3xl font-bold">Choose Question Sources</h1>
          <p className="mt-2 text-slate-400">{examTitle}. Choose how questions should be added to this examination.</p>
        </div>
        {error && <div role="alert" className="rounded-xl border border-red-500/30 bg-red-500/10 p-4 text-sm text-red-300">{error}</div>}
        {message && <div role="status" className="rounded-xl border border-emerald-500/30 bg-emerald-500/10 p-4 text-sm text-emerald-300">{message}</div>}
        {generationOutcome && (
          <section role="alertdialog" aria-labelledby="generation-outcome-title" className="rounded-2xl border border-amber-400/30 bg-amber-400/10 p-5">
            <h2 id="generation-outcome-title" className="text-lg font-semibold text-amber-100">The PDF produced a partial question set</h2>
            <p className="mt-2 text-sm text-slate-200">
              AI generated {generationOutcome.generated} of the {generationOutcome.expected} expected questions. You can continue with these questions and add more from Question Banks or manual entry.
              {generationOutcome.mandatoryShortfall > 0 ? " " + generationOutcome.mandatoryShortfall + " mandatory question(s) still need to be selected." : ""}
            </p>
            <div className="mt-4 flex flex-wrap gap-3">
              <button type="button" onClick={() => router.push("/examiner/exams/" + examId + "/question-bank")} className="rounded-lg bg-cyan-600 px-4 py-2.5 text-sm font-semibold text-white hover:bg-cyan-500">Proceed with generated questions</button>
              <button type="button" onClick={() => { setGenerationOutcome(null); setMessage("Select another PDF to generate additional questions. Previously generated questions are kept."); }} className="rounded-lg border border-white/20 px-4 py-2.5 text-sm font-semibold text-white hover:bg-white/5">Upload another PDF</button>
            </div>
          </section>
        )}

        <section className="rounded-2xl border border-white/10 bg-slate-900 p-5">
          <h2 className="text-lg font-semibold">Question source</h2>
          <div className="mt-4 grid gap-3 md:grid-cols-3">
            {([
              ["pdf", "PDF only", "AI analyses selected PDF files and generates the question pool."],
              ["bank", "Question Bank only", "Choose existing questions from banks created by all examiners."],
              ["both", "Both", "Generate questions from PDFs and add existing Question Bank questions."],
            ] as [SourceMode, string, string][]).map(([value, label, description]) => (
              <label key={value} className={"cursor-pointer rounded-xl border p-4 " + (mode === value ? "border-cyan-400 bg-cyan-500/10" : "border-white/10 bg-slate-800/50")}>
                <span className="flex items-center gap-2 font-semibold"><input type="radio" name="sourceMode" checked={mode === value} onChange={() => setMode(value)} />{label}</span>
                <span className="mt-2 block text-sm text-slate-400">{description}</span>
              </label>
            ))}
          </div>
        </section>

        {mode !== "bank" && (
          <>
            <section className="rounded-2xl border border-white/10 bg-slate-900 p-5">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div><h2 className="text-lg font-semibold">{ownerFilter === "mine" ? "PDFs Created by You" : "PDFs Created by Other Examiners"}</h2><p className="mt-1 text-sm text-slate-400">Choose which examiner's saved PDF library to browse.</p></div>
                <div className="flex flex-wrap gap-2">
                  <button type="button" onClick={() => setOwnerFilter("mine")} aria-pressed={ownerFilter === "mine"} className={"rounded-lg border px-3 py-2 text-sm " + (ownerFilter === "mine" ? "border-cyan-400 bg-cyan-500/10 text-cyan-200" : "border-white/15 text-slate-300")}>Created by you</button>
                  <button type="button" onClick={() => setOwnerFilter("others")} aria-pressed={ownerFilter === "others"} className={"rounded-lg border px-3 py-2 text-sm " + (ownerFilter === "others" ? "border-cyan-400 bg-cyan-500/10 text-cyan-200" : "border-white/15 text-slate-300")}>Created by other examiners</button>
                  <button type="button" onClick={loadSources} disabled={loading} className="rounded-lg border border-white/20 px-3 py-2 text-sm disabled:opacity-50">Refresh</button>
                </div>
              </div>
              {loading ? <p className="py-8 text-center text-slate-400">Loading PDFs...</p> : visiblePdfs.length === 0 ? <p className="py-8 text-center text-slate-400">{ownerFilter === "mine" ? "You have not uploaded any PDFs yet." : "No PDFs from other examiners are available."}</p> : (
                <div className="mt-4 space-y-2">
                  {visiblePdfs.map((pdf) => (
                    <label key={pdf.id} className="flex items-center gap-3 rounded-lg border border-white/10 bg-slate-800/60 p-3">
                      <input type="checkbox" checked={selectedIds.includes(pdf.id)} onChange={(event) => togglePdf(pdf.id, event.target.checked)} />
                      <span className="min-w-0 flex-1"><span className="block font-medium">{pdf.name}</span><span className="block truncate text-xs text-slate-400">{pdf.original_filename}</span><span className="block text-xs text-slate-500">Uploaded by: {pdf.created_by_name || "Deleted account"}</span></span>
                      <span className="text-xs text-slate-400">{formatBytes(pdf.size_bytes)}</span>
                    </label>
                  ))}
                </div>
              )}
            </section>

            <section className="rounded-2xl border border-white/10 bg-slate-900 p-5">
              <h2 className="text-lg font-semibold">Upload new PDF files</h2>
              <p className="mt-1 text-sm text-slate-400">Select one or multiple PDFs. There is no limit on the number of files selected. Each file must be 15 MB or smaller.</p>
              <input type="file" accept="application/pdf,.pdf" multiple onChange={handleFiles} className="mt-4 block w-full rounded-lg border border-dashed border-slate-600 bg-slate-800 p-4 text-sm text-slate-300" />
              {newFiles.length > 0 && <div className="mt-4 space-y-2">
                {newFiles.map((file, index) => <div key={file.name + index} className="flex items-center gap-3 rounded-lg bg-slate-800 p-3 text-sm"><span className="min-w-0 flex-1 truncate">{file.name}</span><span className="text-xs text-slate-400">{formatBytes(file.size)}</span><button type="button" onClick={() => removeNewFile(index)} className="text-red-300 hover:text-red-200">Remove</button></div>)}
                <p className="text-xs text-slate-400">{newFiles.length} new file(s) · {formatBytes(selectedFilesSize)} total</p>
              </div>}
            </section>
            <section className="rounded-xl border border-cyan-500/20 bg-cyan-500/5 p-4 text-sm text-slate-300">
              <p className="font-semibold text-cyan-200">How AI will build the question pool</p>
              <p className="mt-1">The selected PDFs will be analysed using the configured question count, question types, difficulty levels and marks. AI will create a larger eligible pool where possible, allowing different students to receive randomized question sets. Questions are saved in this examination only; your original PDF files remain in your PDF library.</p>
            </section>
          </>
        )}

        <div className="flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-white/10 bg-slate-900 p-5">
          <Link href="/staff/manage-exams" className="rounded-lg border border-white/20 px-4 py-3 text-sm">Cancel</Link>
          {mode === "bank" ? (
            <button type="button" onClick={continueWithBankOnly} className="rounded-lg bg-blue-600 px-5 py-3 text-sm font-semibold hover:bg-blue-500">Choose Question Bank Questions</button>
          ) : working ? (
            <div className="flex min-w-[220px] items-center gap-3" role="status" aria-live="polite">
              <div role="progressbar" aria-label="Estimated PDF question generation progress" aria-valuemin={0} aria-valuemax={100} aria-valuenow={generationPercent} className="h-2 min-w-0 flex-1 overflow-hidden rounded-full bg-slate-700">
                <div className="h-full rounded-full transition-all duration-300" style={{ width: generationPercent + "%", backgroundColor: `hsl(${Math.round(rainbowHueForProgress(generationPercent))}, 100%, 50%)` }} />
              </div>
              <strong className="min-w-[3.5rem] text-right text-sm tabular-nums text-white">{generationPercent}%</strong>
            </div>
          ) : (
            <button type="button" onClick={generateFromPdfs} disabled={loading} className="rounded-lg bg-blue-600 px-5 py-3 text-sm font-semibold hover:bg-blue-500 disabled:opacity-50">{mode === "both" ? "Generate Questions & Continue to Question Banks" : "Analyse PDFs & Generate Questions"}</button>
          )}
        </div>
      </div>
    </main>
  );
}
