"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import AdminSectionNavigation from "../components/AdminSectionNavigation";
import { formatISTDateTime } from "@/lib/utils";

const API_URL = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";
type PdfBank = { id:number; name:string; original_filename:string; created_at?:string|null; size_bytes:number; created_by?:number; created_by_name:string };

export default function AdminPDFQuestionBanksPage() {
  const router = useRouter();
  const [authorized, setAuthorized] = useState(false);
  const [loading, setLoading] = useState(true);
  const [banks, setBanks] = useState<PdfBank[]>([]);
  const [error, setError] = useState("");
  const [previewUrl, setPreviewUrl] = useState("");
  const [previewName, setPreviewName] = useState("");
  const [openingId, setOpeningId] = useState<number|null>(null);

  const load = useCallback(async () => {
    const token = localStorage.getItem("examguard_access_token");
    if (!token) { router.replace("/login"); return; }
    setLoading(true); setError("");
    try {
      const headers = { Authorization: "Bearer " + token };
      const [profileResponse, response] = await Promise.all([
        fetch(API_URL + "/users/me", { headers, cache: "no-store" }),
        fetch(API_URL + "/question-banks/pdf/browse", { headers, cache: "no-store" }),
      ]);
      const profile = await profileResponse.json().catch(() => ({}));
      const data = await response.json().catch(() => ({}));
      if (!profileResponse.ok || !response.ok) throw new Error(data.detail || "Unable to load PDF question banks.");
      if (profile.role !== "admin") { router.replace(profile.role === "examiner" ? "/examiner/dashboard" : "/login"); return; }
      const requestedCreator = new URLSearchParams(window.location.search).get("created_by");
      const allBanks = Array.isArray(data) ? data as PdfBank[] : [];
      setAuthorized(true); setBanks(requestedCreator ? allBanks.filter((bank) => Number(bank.created_by) === Number(requestedCreator)) : allBanks);
    } catch (e) { setError(e instanceof Error ? e.message : "Unable to load PDF question banks."); }
    finally { setLoading(false); }
  }, [router]);

  useEffect(() => { void load(); }, [load]);
  useEffect(() => () => { if (previewUrl) URL.revokeObjectURL(previewUrl); }, [previewUrl]);

  async function openPdf(bank: PdfBank) {
    const token = localStorage.getItem("examguard_access_token");
    if (!token) { router.replace("/login"); return; }
    setOpeningId(bank.id); setError("");
    try {
      const response = await fetch(API_URL + "/question-banks/pdf/" + bank.id + "/view", { headers: { Authorization: "Bearer " + token }, cache: "no-store" });
      if (!response.ok) { const data = await response.json().catch(() => ({})); throw new Error(data.detail || "Unable to open this PDF."); }
      const nextUrl = URL.createObjectURL(await response.blob());
      setPreviewUrl((current) => { if (current) URL.revokeObjectURL(current); return nextUrl; });
      setPreviewName(bank.name + " — " + bank.original_filename);
    } catch (e) { setError(e instanceof Error ? e.message : "Unable to open this PDF."); }
    finally { setOpeningId(null); }
  }

  if (loading) return <main className="flex min-h-screen items-center justify-center bg-slate-950 text-white">Loading PDF question banks...</main>;
  if (!authorized) return null;
  return (
    <main className="min-h-screen bg-slate-950 text-white">
      <header className="border-b border-white/10 bg-slate-900"><div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-4 px-6 py-5"><div><Link href="/admin/dashboard" className="text-2xl font-bold">ExamGuard <span className="text-blue-400">AI</span></Link><p className="mt-1 text-sm text-slate-400">Administrator / PDF Question Banks · Read only</p></div><AdminSectionNavigation previousHref="/admin/sections/question-banks" previousLabel="Question Bank" /></div></header>
      <div className="mx-auto max-w-7xl space-y-6 px-6 py-10">
        <div className="flex flex-wrap items-end justify-between gap-3"><div><h1 className="text-3xl font-bold">PDF Question Banks</h1><p className="mt-2 text-sm text-slate-400">View PDF files uploaded by all Examiners. Admins cannot upload, edit, or delete these files.</p></div><button type="button" onClick={() => void load()} className="rounded-lg border border-white/20 px-4 py-2 text-sm hover:bg-white/10">Refresh</button></div>
        {error && <p role="alert" className="rounded-xl border border-red-500/30 bg-red-500/10 p-4 text-sm text-red-300">{error}</p>}
        <section className="rounded-2xl border border-white/10 bg-slate-900 p-5"><p className="mb-4 text-sm text-slate-400">{banks.length} PDF file(s)</p>
          {banks.length === 0 ? <p className="py-10 text-center text-slate-400">No PDF question banks have been uploaded.</p> : <div className="grid gap-3 md:grid-cols-2">{banks.map((bank) => <article key={bank.id} className="rounded-xl border border-white/10 bg-slate-800/70 p-4"><div className="flex flex-wrap items-start justify-between gap-3"><div><h2 className="font-semibold">{bank.name}</h2><p className="mt-1 text-xs text-slate-400">{bank.original_filename}</p><p className="mt-2 text-xs text-slate-500">Uploaded by {bank.created_by_name} · {formatISTDateTime(bank.created_at, "Date unavailable")} · {(bank.size_bytes/1024/1024).toFixed(2)} MB</p></div><button type="button" disabled={openingId===bank.id} onClick={() => void openPdf(bank)} className="rounded-lg bg-cyan-600 px-4 py-2 text-sm font-semibold text-white hover:bg-cyan-500 disabled:opacity-50">{openingId===bank.id?"Opening...":"View PDF"}</button></div></article>)}</div>}
        </section>
        {previewUrl && <section className="overflow-hidden rounded-2xl border border-white/10 bg-slate-900"><div className="flex flex-wrap items-center justify-between gap-3 border-b border-white/10 p-4"><h2 className="font-semibold">{previewName}</h2><button type="button" onClick={() => { URL.revokeObjectURL(previewUrl); setPreviewUrl(""); setPreviewName(""); }} className="rounded-lg border border-white/20 px-3 py-2 text-sm hover:bg-white/10">Close preview</button></div><iframe title="PDF question bank preview" src={previewUrl} className="h-[75vh] w-full bg-white" /></section>}
      </div>
    </main>
  );
}