"use client";
import { formatISTDateTime } from "@/lib/utils";

import { FormEvent, useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import ActionProgressBar from "@/components/ActionProgressBar";
import { useRouter } from "next/navigation";
import AdminSectionNavigation from "../../admin/components/AdminSectionNavigation";

const API_URL = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";
type PdfBank = { id: number; name: string; original_filename: string; created_at?: string | null; size_bytes: number };
type Bank = {
  id: number; name: string; description?: string | null; subject?: string | null;
  question_count: number; question_types?: Record<string, number>;
  difficulty_counts?: Record<string, number>; maximum_marks?: number;
  created_at?: string | null;
  created_by_name?: string;
  created_by_role?: string;
};

const typeLabels: Record<string, string> = {
  MCQ: "MCQ", multi_select: "Multi-select", short_answer: "Short answer",
  long_answer: "Long answer", image_upload: "Image upload",
};
function formatDate(value?: string | null) {
  if (!value) return "Not available";
  return formatISTDateTime(value);
}

export default function QuestionBanksPage() {
  const router = useRouter();
  const [banks, setBanks] = useState<Bank[]>([]);
  const [pdfBanks, setPdfBanks] = useState<PdfBank[]>([]);
  const [showCreateForm, setShowCreateForm] = useState(false);
  const [showPdfUpload, setShowPdfUpload] = useState(false);
  const [pdfName, setPdfName] = useState("");
  const [pdfFile, setPdfFile] = useState<File | null>(null);
  const [name, setName] = useState("");
  const [subject, setSubject] = useState("");
  const [description, setDescription] = useState("");
  const [error, setError] = useState("");
  const [working, setWorking] = useState(false);
  const [workingBankId, setWorkingBankId] = useState<number | null>(null);
  const [workingPdfId, setWorkingPdfId] = useState<number | null>(null);
  const [workingLabel, setWorkingLabel] = useState("Loading...");
  const [search, setSearch] = useState("");
  const [sortBy, setSortBy] = useState("newest");
  const [dashboardHref, setDashboardHref] = useState("/examiner/dashboard");
  const [activeSection, setActiveSection] = useState<"banks" | "pdf">("banks");
  const [uploadProgress, setUploadProgress] = useState(0);

  const headers = useCallback(() => {
    const token = localStorage.getItem("examguard_access_token");
    if (!token) { router.replace("/login"); return null; }
    return { Authorization: `Bearer ${token}`, "Content-Type": "application/json" };
  }, [router]);

  const loadBanks = useCallback(async () => {
    const auth = headers();
    if (!auth) return;
    const [profileResponse, response, pdfResponse] = await Promise.all([
      fetch(`${API_URL}/users/me`, { headers: auth, cache: "no-store" }),
      fetch(`${API_URL}/question-banks`, { headers: auth, cache: "no-store" }),
      fetch(`${API_URL}/question-banks/pdf`, { headers: auth, cache: "no-store" }),
    ]);
    const profile = await profileResponse.json().catch(() => ({}));
    const data = await response.json().catch(() => ({}));
    const pdfData = await pdfResponse.json().catch(() => []);
    if (profileResponse.status === 401 || response.status === 401 || pdfResponse.status === 401) { router.replace("/login"); return; }
    if (!profileResponse.ok || !response.ok || !pdfResponse.ok) throw new Error(data.detail || "Unable to load your question banks.");
    if (profile.role !== "examiner") { router.replace(profile.role === "admin" ? "/admin/dashboard" : "/login"); return; }
    setDashboardHref("/examiner/dashboard");
    setBanks(Array.isArray(data) ? data : []);
    setPdfBanks(Array.isArray(pdfData) ? pdfData : []);
  }, [headers, router]);

  useEffect(() => { loadBanks().catch((e) => setError(e.message)); }, [loadBanks]);

  const visibleBanks = useMemo(() => [...banks]
    .filter((bank) => [bank.name, bank.subject, bank.description]
      .some((value) => String(value || "").toLowerCase().includes(search.trim().toLowerCase())))
    .sort((a, b) => {
      if (sortBy === "name") return a.name.localeCompare(b.name);
      if (sortBy === "questions-low") return a.question_count - b.question_count;
      if (sortBy === "questions-high") return b.question_count - a.question_count;
      if (sortBy === "marks-high") return (b.maximum_marks || 0) - (a.maximum_marks || 0);
      if (sortBy === "oldest") return new Date(a.created_at || 0).getTime() - new Date(b.created_at || 0).getTime();
      return new Date(b.created_at || 0).getTime() - new Date(a.created_at || 0).getTime() || b.id - a.id;
    }), [banks, search, sortBy]);

  async function editBank(bank: Bank) {
    const nextName = window.prompt("Question bank name", bank.name);
    if (nextName === null) return;
    const nextSubject = window.prompt("Subject (leave empty for none)", bank.subject || "");
    if (nextSubject === null) return;
    const nextDescription = window.prompt("Description (leave empty for none)", bank.description || "");
    if (nextDescription === null) return;
    const auth = headers(); if (!auth) return;
    setWorkingBankId(bank.id);
    setWorkingLabel("Updating question bank...");
    setError("");
    try {
      const response = await fetch(`${API_URL}/question-banks/${bank.id}`, {
        method: "PATCH", headers: auth,
        body: JSON.stringify({ name: nextName.trim(), subject: nextSubject.trim() || null, description: nextDescription.trim() || null }),
      });
      const data = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(data.detail || "Unable to update question bank.");
      setBanks((current) => current.map((item) => item.id === bank.id ? {
        ...item,
        name: nextName.trim(),
        subject: nextSubject.trim() || null,
        description: nextDescription.trim() || null,
      } : item));
    } catch (e) {
      setError(e instanceof Error ? e.message : "Unable to update question bank.");
    } finally {
      setWorkingBankId(null);
    }
  }

  async function createBank(event: FormEvent) {
    event.preventDefault(); setError(""); setWorkingLabel("Creating question bank..."); setWorking(true);
    try {
      const auth = headers(); if (!auth) return;
      const response = await fetch(`${API_URL}/question-banks`, {
        method: "POST", headers: auth,
        body: JSON.stringify({ name: name.trim(), subject: subject.trim() || null, description: description.trim() || null }),
      });
      const data = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(data.detail || "Unable to create question bank.");
      setName(""); setSubject(""); setDescription("");
      router.push(`/examiner/question-banks/${data.bank_id}`);
    } catch (e) { setError(e instanceof Error ? e.message : "Unable to create question bank."); }
    finally { setWorking(false); }
  }

  async function uploadPdf(event: FormEvent) {
    event.preventDefault();
    if (!pdfName.trim()) { setError("Enter a name for this PDF question bank."); return; }
    if (pdfName.trim().length > 150) { setError("The PDF question bank name must be 150 characters or fewer."); return; }
    if (!pdfFile) { setError("Choose a PDF file to upload."); return; }
    if (!pdfFile.name.toLowerCase().endsWith(".pdf") || (pdfFile.type && !["application/pdf", "application/octet-stream"].includes(pdfFile.type))) {
      setError("Choose a valid PDF file. Other file types are not allowed."); return;
    }
    if (pdfFile.size === 0) { setError("The selected PDF file is empty."); return; }
    if (pdfFile.size > 15 * 1024 * 1024) { setError("PDF files must be 15 MB or smaller."); return; }
    const signature = new Uint8Array(await pdfFile.slice(0, 5).arrayBuffer());
    if (new TextDecoder().decode(signature) !== "%PDF-") { setError("The selected file is not a valid PDF."); return; }
    const auth = headers(); if (!auth) return;
    setWorkingLabel("Uploading PDF question bank..."); setWorking(true); setError("");
    try {
      const form = new FormData(); form.append("name", pdfName.trim()); form.append("file", pdfFile);
      await new Promise<void>((resolve, reject) => {
        const xhr = new XMLHttpRequest();
        xhr.open("POST", API_URL + "/question-banks/pdf");
        xhr.setRequestHeader("Authorization", auth.Authorization);
        xhr.upload.onprogress = (progressEvent) => {
          if (progressEvent.lengthComputable) {
            setUploadProgress(Math.min(100, Math.round((progressEvent.loaded / progressEvent.total) * 100)));
          }
        };
        xhr.onload = () => {
          let responseData: Record<string, unknown> = {};
          try { responseData = JSON.parse(xhr.responseText || "{}"); } catch { responseData = {}; }
          if (xhr.status >= 200 && xhr.status < 300) {
            setUploadProgress(100);
            resolve();
          } else {
            reject(new Error(String(responseData.detail || "Unable to upload PDF.")));
          }
        };
        xhr.onerror = () => reject(new Error("Network error while uploading PDF. Please try again."));
        xhr.onabort = () => reject(new Error("PDF upload was cancelled."));
        xhr.send(form);
      });
      setPdfName(""); setPdfFile(null); setShowPdfUpload(false); setUploadProgress(0);
      const fileInput = document.getElementById("examiner-pdf-file") as HTMLInputElement | null; if (fileInput) fileInput.value = "";
      const pdfResponse = await fetch(`${API_URL}/question-banks/pdf`, { headers: auth, cache: "no-store" });
      const pdfData = await pdfResponse.json().catch(() => []);
      if (!pdfResponse.ok) throw new Error("PDF uploaded, but the refreshed PDF list could not be loaded.");
      setPdfBanks(Array.isArray(pdfData) ? pdfData : []);
    } catch (e) { setUploadProgress(0); setError(e instanceof Error ? e.message : "Unable to upload PDF."); }
    finally { setWorking(false); }
  }

  async function downloadPdf(item: PdfBank) {
    const auth = headers(); if (!auth) return;
    try {
      const response = await fetch(API_URL + "/question-banks/pdf/" + item.id + "/download", { headers: { Authorization: auth.Authorization } });
      if (!response.ok) { const data = await response.json().catch(() => ({})); throw new Error(data.detail || "Unable to download PDF."); }
      const blob = await response.blob(); const url = URL.createObjectURL(blob);
      const anchor = document.createElement("a"); anchor.href = url; anchor.download = item.original_filename; document.body.appendChild(anchor); anchor.click(); anchor.remove(); URL.revokeObjectURL(url);
    } catch (e) { setError(e instanceof Error ? e.message : "Unable to download PDF."); }
  }

  async function deletePdf(id: number) {
    if (!window.confirm("Delete this uploaded PDF question bank?")) return;
    const auth = headers(); if (!auth) return;
    setWorkingPdfId(id);
    setWorkingLabel("Deleting PDF question bank...");
    setError("");
    try {
      const response = await fetch(API_URL + "/question-banks/pdf/" + id, { method: "DELETE", headers: auth });
      const data = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(data.detail || "Unable to delete PDF.");
      setPdfBanks((current) => current.filter((item) => item.id !== id));
    } catch (e) { setError(e instanceof Error ? e.message : "Unable to delete PDF."); }
    finally { setWorkingPdfId(null); }
  }

  async function deleteBank(id: number) {
    if (!window.confirm("Delete this question bank? Unused questions may also be deleted. Questions used in other banks, examinations, or student records will be kept.")) return;
    const auth = headers(); if (!auth) return;
    setWorkingBankId(id);
    setWorkingLabel("Deleting question bank...");
    setError("");
    try {
      const response = await fetch(`${API_URL}/question-banks/${id}`, { method: "DELETE", headers: auth });
      const data = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(data.detail || "Unable to delete question bank.");
      setBanks((current) => current.filter((item) => item.id !== id));
    } catch (e) {
      setError(e instanceof Error ? e.message : "Unable to delete question bank.");
    } finally {
      setWorkingBankId(null);
    }
  }

  return <main className="min-h-screen bg-slate-950 text-white">
    <header className="border-b border-white/10 bg-slate-900 px-6 py-5">
      <div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-3">
        <div><Link href={dashboardHref} className="text-2xl font-bold">ExamGuard <span className="text-blue-400">AI</span></Link><p className="text-sm text-slate-400">Manage Question Banks</p></div>
        <AdminSectionNavigation previousHref="/examiner/dashboard" previousLabel="Dashboard" dashboardHref={dashboardHref} />
      </div>
    </header>
    <div className="mx-auto max-w-7xl space-y-8 px-6 py-10">
      <div className="flex flex-wrap items-end justify-between gap-4"><div><h1 className="text-3xl font-bold">Manage Question Banks</h1><p className="mt-2 text-slate-400">Manage only the question banks and PDF files uploaded by your account.</p></div><div className="flex flex-wrap gap-2"><button type="button" onClick={()=>{setShowCreateForm(v=>!v);setShowPdfUpload(false);setActiveSection("banks");}} className="rounded-lg bg-cyan-600 px-4 py-3 text-sm font-semibold hover:bg-cyan-500">{showCreateForm?"Close":"Create Question Bank"}</button><button type="button" onClick={()=>{setShowPdfUpload(v=>!v);setShowCreateForm(false);setActiveSection("pdf");}} className="rounded-lg border border-white/20 px-4 py-3 text-sm font-semibold hover:bg-white/5">{showPdfUpload?"Close":"Upload PDF"}</button></div></div>
      {error && <p role="alert" className="rounded-lg bg-red-500/10 p-4 text-red-300">{error}</p>}
      {showCreateForm && <form onSubmit={createBank} className="space-y-4 rounded-2xl border border-white/10 bg-slate-900 p-6">
        <h2 className="text-xl font-semibold">Create a Question Bank</h2>
        <div className="grid gap-4 sm:grid-cols-2">
          <label className="text-sm">Bank name<input required maxLength={150} value={name} onChange={e=>setName(e.target.value)} className="mt-2 w-full rounded-lg border border-slate-700 bg-slate-800 p-3" placeholder="Example: Mathematics" /></label>
          <label className="text-sm">Subject (optional)<input maxLength={100} value={subject} onChange={e=>setSubject(e.target.value)} className="mt-2 w-full rounded-lg border border-slate-700 bg-slate-800 p-3" /></label>
        </div>
        <label className="block text-sm">Description (optional)<textarea maxLength={500} value={description} onChange={e=>setDescription(e.target.value)} className="mt-2 w-full rounded-lg border border-slate-700 bg-slate-800 p-3" rows={2} /></label>
        <ActionProgressBar active={working && workingLabel === "Creating question bank..."} label={workingLabel} />
        <button disabled={working} className="rounded-lg bg-blue-600 px-5 py-3 font-semibold disabled:opacity-50">{working ? "Creating..." : "Create Bank"}</button>
      </form>}
      {showPdfUpload && <form onSubmit={uploadPdf} className="space-y-4 rounded-2xl border border-white/10 bg-slate-900 p-6"><div><h2 className="text-xl font-semibold">Upload PDF Question Bank</h2><p className="mt-1 text-sm text-slate-400">Give the PDF a name so you can identify it later. Maximum file size: 15 MB.</p></div><label className="block text-sm">PDF question bank name<input required maxLength={150} value={pdfName} onChange={e=>setPdfName(e.target.value)} className="mt-2 w-full rounded-lg border border-slate-700 bg-slate-800 p-3" placeholder="Example: Physics Question Paper Set" /></label><label className="block text-sm">Choose PDF file<input id="examiner-pdf-file" required type="file" accept="application/pdf,.pdf" onChange={e=>{const selected=e.target.files?.[0]||null;setPdfFile(selected);setError("");}} className="mt-2 block w-full text-sm text-slate-300 file:mr-3 file:rounded-lg file:border-0 file:bg-slate-700 file:px-3 file:py-2 file:text-white" /></label>{pdfFile&&<p className={pdfFile.size>15*1024*1024?"text-xs text-red-300":"text-xs text-slate-400"}>Selected: {pdfFile.name} ({(pdfFile.size/1024/1024).toFixed(2)} MB) · Maximum 15 MB</p>}<ActionProgressBar active={working && workingLabel === "Uploading PDF question bank..."} label={workingLabel} progress={uploadProgress} /><button disabled={working} className="rounded-lg bg-cyan-600 px-5 py-3 font-semibold disabled:opacity-50">{working?"Uploading...":"Upload PDF"}</button></form>}
      <div className="flex flex-wrap gap-2 rounded-xl border border-white/10 bg-slate-900 p-2" role="tablist" aria-label="Question bank type">
        <button type="button" role="tab" aria-selected={activeSection === "banks"} onClick={() => setActiveSection("banks")} className={`rounded-lg px-5 py-2.5 text-sm font-semibold transition ${activeSection === "banks" ? "bg-cyan-600 text-white shadow-sm" : "text-slate-400 hover:bg-white/5 hover:text-white"}`}>Question Banks</button>
        <button type="button" role="tab" aria-selected={activeSection === "pdf"} onClick={() => setActiveSection("pdf")} className={`rounded-lg px-5 py-2.5 text-sm font-semibold transition ${activeSection === "pdf" ? "bg-cyan-600 text-white shadow-sm" : "text-slate-400 hover:bg-white/5 hover:text-white"}`}>PDF Files</button>
      </div>
      {activeSection === "banks" && <section className="space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <h2 className="text-xl font-semibold">My Question Banks ({visibleBanks.length})</h2>
          <div className="flex flex-wrap gap-2">
            <input type="search" value={search} onChange={e=>setSearch(e.target.value)} placeholder="Search my banks" aria-label="Search my question banks" className="rounded-lg border border-white/15 bg-slate-800 px-3 py-2 text-sm"/>
            <select value={sortBy} onChange={e=>setSortBy(e.target.value)} aria-label="Sort my question banks" className="rounded-lg border border-white/15 bg-slate-800 px-3 py-2 text-sm">
              <option value="newest">Newest first</option><option value="oldest">Oldest first</option><option value="name">Name A to Z</option><option value="questions-low">Fewest questions</option><option value="questions-high">Most questions</option><option value="marks-high">Maximum marks: high to low</option>
            </select>
          </div>
        </div>
        {visibleBanks.length === 0 ? <p className="rounded-xl border border-white/10 p-6 text-slate-400">{banks.length === 0 ? "You have not created any question banks yet." : "No question banks match your search."}</p> : (
          <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
            {visibleBanks.map(bank=><article key={bank.id} className="flex h-full flex-col rounded-xl border border-white/10 bg-slate-900 p-5">
              <div className="flex-1">
                <h3 className="text-lg font-semibold">{bank.name}</h3>
                <p className="mt-1 text-sm text-cyan-300">{bank.subject || "Subject not specified"}</p>
                {bank.description && <p className="mt-2 text-sm text-slate-400">{bank.description}</p>}
                <div className="mt-4 grid grid-cols-2 gap-3">
                  <div className="rounded-lg bg-slate-800 p-3"><p className="text-xs text-slate-400">Questions</p><p className="mt-1 font-semibold">{bank.question_count}</p></div>
                  <div className="rounded-lg bg-slate-800 p-3"><p className="text-xs text-slate-400">Maximum marks</p><p className="mt-1 font-semibold">{Number(bank.maximum_marks || 0).toLocaleString()}</p></div>
                </div>
                <p className="mt-4 text-xs font-semibold uppercase tracking-wide text-slate-400">Difficulty levels</p>
                <div className="mt-2 flex flex-wrap gap-2">{["easy","medium","hard"].map(level=><span key={level} className="rounded-md bg-slate-800 px-2.5 py-1.5 text-xs capitalize text-slate-300">{level}: {bank.difficulty_counts?.[level] || 0}</span>)}</div>
                <p className="mt-4 text-xs font-semibold uppercase tracking-wide text-slate-400">Question types</p>
                <div className="mt-2 flex flex-wrap gap-2">{Object.entries(typeLabels).map(([type,label])=><span key={type} className="rounded-md bg-slate-800 px-2.5 py-1.5 text-xs text-slate-300">{label}: {bank.question_types?.[type] || 0}</span>)}</div>
                <div className="mt-4 border-t border-white/10 pt-3 text-xs text-slate-400"><p><span className="font-medium text-slate-200">By you</span></p><p className="mt-1">Created: {formatDate(bank.created_at)}</p></div>
              </div>
              <ActionProgressBar active={workingBankId === bank.id} label={workingLabel} />
              <div className="mt-5 flex flex-wrap gap-2">
                <Link href={`/examiner/question-banks/${bank.id}`} className="rounded-lg bg-cyan-600 px-3 py-2 text-sm font-semibold">View / Manage Questions</Link>
                <button type="button" onClick={()=>editBank(bank)} disabled={workingBankId !== null} className="rounded-lg border border-white/20 px-3 py-2 text-sm disabled:cursor-not-allowed disabled:opacity-50">{workingBankId === bank.id ? "Saving..." : "Edit Bank"}</button>
                <button type="button" onClick={()=>deleteBank(bank.id)} disabled={workingBankId !== null} className="rounded-lg border border-red-500/40 px-3 py-2 text-sm text-red-300 disabled:cursor-not-allowed disabled:opacity-50">{workingBankId === bank.id ? "Deleting..." : "Delete Bank"}</button>
              </div>
            </article>)}
          </div>
        )}
      </section>}
      {activeSection === "pdf" && <section className="space-y-4"><div className="flex items-center justify-between gap-3"><h2 className="text-xl font-semibold">My PDF Question Banks ({pdfBanks.length})</h2><span className="text-xs text-slate-500">Private to your examiner account</span></div>{pdfBanks.length===0?<p className="rounded-xl border border-white/10 p-6 text-slate-400">You have not uploaded any PDF question banks yet.</p>:<div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">{pdfBanks.map(item=><article key={item.id} className="rounded-xl border border-white/10 bg-slate-900 p-5"><div className="flex items-start gap-3"><div className="rounded-lg bg-red-500/10 p-3 text-red-300">PDF</div><div className="min-w-0 flex-1"><h3 className="break-words font-semibold">{item.name}</h3><p className="mt-1 break-all text-xs text-slate-400">{item.original_filename}</p><p className="mt-1 text-xs text-slate-400">Uploaded by: <span className="font-medium text-slate-200">You</span></p><p className="mt-2 text-xs text-slate-500">{(item.size_bytes/1024/1024).toFixed(2)} MB · {formatDate(item.created_at)}</p></div></div><ActionProgressBar active={workingPdfId === item.id} label={workingLabel} /><div className="mt-4 flex flex-wrap gap-2"><button type="button" onClick={()=>downloadPdf(item)} className="rounded-lg bg-cyan-600 px-3 py-2 text-sm font-semibold">Download PDF</button><button type="button" onClick={()=>deletePdf(item.id)} disabled={workingPdfId !== null} className="rounded-lg border border-red-500/40 px-3 py-2 text-sm text-red-300 disabled:opacity-50">{workingPdfId === item.id ? "Deleting..." : "Delete"}</button></div></article>)}</div>}</section>}
    </div>
  </main>;
}
