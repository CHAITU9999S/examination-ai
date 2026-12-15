"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { formatISTDateTime } from "@/lib/utils";
import ProctoringReportPanel from "@/components/ProctoringReportPanel";

const API_URL = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";
type Event = { event_id:number; event_type:string; description?:string|null; suspicion_points?:number|null; cumulative_suspicion_score?:number|null; created_at?:string|null; snapshot_data?:string|null };
type Block = { request_id:number; activity_type:string; block_reason:string; status:string; unblock_reason?:string|null; unblocked_by?:string|null; blocked_at?:string|null; unblocked_at?:string|null };
type Review = { session_id:number; exam_id:number; exam_title:string; creator_name?:string|null; student_id:number; student_name:string; session_status:string; started_at?:string|null; submitted_at?:string|null; suspicion_score:number; auto_flagged:boolean; tab_switch_count:number; tab_switch_threshold?:number|null; events:Event[]; block_history?:Block[] };
function date(value?:string|null) { return formatISTDateTime(value, "—"); }

export default function FlaggedSessionDetailPage() {
  const params = useParams<{sessionId:string}>();
  const router = useRouter();
  const sessionId = Number(params.sessionId);
  const [review, setReview] = useState<Review|null>(null);
  const [dashboardHref, setDashboardHref] = useState("/admin/dashboard");
  const [viewerRole, setViewerRole] = useState<"admin" | "examiner" | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [unblockRequestId, setUnblockRequestId] = useState<number | null>(null);
  const [unblockReason, setUnblockReason] = useState("");
  const [unblockGrantsUsed, setUnblockGrantsUsed] = useState(0);
  const [unblocking, setUnblocking] = useState(false);
  const [success, setSuccess] = useState("");
  const load = useCallback(async () => {
    const token = localStorage.getItem("examguard_access_token");
    if (!token) { router.replace("/login"); return; }
    if (!Number.isInteger(sessionId) || sessionId <= 0) { setError("Invalid flagged session."); setLoading(false); return; }
    setLoading(true); setError("");
    try {
      const headers = { Authorization: "Bearer " + token };
      const [profileResponse, response, flaggedResponse] = await Promise.all([
        fetch(API_URL + "/users/me", { headers, cache: "no-store" }),
        fetch(API_URL + "/exam-sessions/" + sessionId + "/proctoring/history", { headers, cache: "no-store" }),
        fetch(API_URL + "/exam-sessions/proctoring/flagged", { headers, cache: "no-store" }),
      ]);
      const profile = await profileResponse.json().catch(() => ({}));
      const data = await response.json().catch(() => ({}));
      const flaggedData = await flaggedResponse.json().catch(() => ({}));
      if (!profileResponse.ok || !response.ok || !flaggedResponse.ok) throw new Error(data.detail || flaggedData.detail || "Unable to load this flagged session.");
      if (profile.role !== "admin" && profile.role !== "examiner") { router.replace("/login"); return; }
      setDashboardHref(profile.role === "admin" ? "/admin/dashboard" : "/examiner/dashboard");
      setViewerRole(profile.role);
      const flagged = (Array.isArray(flaggedData.sessions) ? flaggedData.sessions : []).find((item: Review) => Number(item.session_id) === sessionId);
      setReview({ ...(data as Review), block_history: flagged?.block_history || [] });
      if (flagged) {
        const countsResponse = await fetch(API_URL + "/unblock-requests/counts?exam_id=" + flagged.exam_id + "&student_id=" + flagged.student_id, { headers, cache: "no-store" });
        const counts = await countsResponse.json().catch(() => ({}));
        if (countsResponse.ok) setUnblockGrantsUsed(Number(counts.unblocked_count || 0));
      }
    } catch (e) { setError(e instanceof Error ? e.message : "Unable to load this flagged session."); }
    finally { setLoading(false); }
  }, [router, sessionId]);
  useEffect(() => { void load(); }, [load]);

  async function submitUnblock() {
    if (unblockRequestId === null || !unblockReason.trim() || unblocking) return;
    const token = localStorage.getItem("examguard_access_token");
    if (!token) { setError("Please sign in again."); return; }
    setUnblocking(true); setError(""); setSuccess("");
    try {
      const response = await fetch(API_URL + "/unblock-requests/" + unblockRequestId + "/decision", {
        method: "POST",
        headers: { Authorization: "Bearer " + token, "Content-Type": "application/json" },
        body: JSON.stringify({ decision: "grant", reason: unblockReason.trim() }),
      });
      const result = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(result.detail || "Unable to unblock this examination.");
      setSuccess(result.message || "Examination access has been unblocked.");
      setUnblockRequestId(null); setUnblockReason("");
      await load();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Unable to unblock this examination.");
    } finally { setUnblocking(false); }
  }
  if (loading) return <main className="flex min-h-screen items-center justify-center bg-slate-950 text-slate-300">Loading flagged session review...</main>;
  return (
    <main className="min-h-screen bg-slate-950 text-white">
      <header className="border-b border-white/10 bg-slate-900"><div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-3 px-5 py-5"><div><Link href={dashboardHref} className="text-2xl font-bold">ExamGuard <span className="text-blue-400">AI</span></Link><p className="mt-1 text-sm text-slate-400">Flagged Sessions / Detailed Review</p></div><Link href="/staff/proctoring" className="rounded-lg border border-white/20 px-4 py-2 text-sm hover:bg-white/10">← All flagged sessions</Link></div></header>
      <div className="mx-auto max-w-6xl space-y-6 px-5 py-8">
        {success && <p role="status" className="rounded-xl border border-emerald-500/30 bg-emerald-500/10 p-4 text-emerald-200">{success}</p>}
        {error && <p role="alert" className="rounded-xl border border-red-500/30 bg-red-500/10 p-4 text-red-300">{error}</p>}
        {review && <>
          <section className="rounded-2xl border border-white/10 bg-slate-900 p-6"><div className="flex flex-wrap items-start justify-between gap-3"><div><p className="text-sm font-semibold text-rose-300">Flagged examination session #{review.session_id}</p><h1 className="mt-2 text-3xl font-bold">{review.exam_title}</h1><p className="mt-2 text-slate-400">{review.student_name} · Student ID {review.student_id}</p><p className="mt-1 text-xs text-slate-500">Created by: {review.creator_name || "Unknown"}</p></div><span className="rounded-xl border border-rose-400/30 bg-rose-500/10 px-4 py-3 text-xl font-bold text-rose-200">{Number(review.suspicion_score || 0).toFixed(0)} / 100</span></div>
            <div className="mt-6 grid gap-3 sm:grid-cols-2 lg:grid-cols-4">{[["Session status",review.session_status],["Tab switches",String(review.tab_switch_count)+" / "+String(review.tab_switch_threshold ?? "—")],["Automatic flag",review.auto_flagged?"Yes":"No"],["Proctoring events",String(review.events?.length || 0)],["Started",date(review.started_at)],["Submitted",date(review.submitted_at)]].map(([label,value])=><div key={label} className="rounded-xl border border-white/10 bg-slate-800/70 p-4"><p className="text-xs text-slate-400">{label}</p><p className="mt-2 font-semibold">{value}</p></div>)}</div>
          </section>
          <ProctoringReportPanel sessionId={sessionId} showCharts />

          <section className="rounded-2xl border border-rose-400/20 bg-slate-900 p-6"><h2 className="text-xl font-bold">Blocking and unblocking history</h2>{!review.block_history?.length?<p className="mt-3 text-sm text-slate-400">No blocking or unblocking records were found for this session.</p>:<div className="mt-4 space-y-3">{review.block_history.map((item)=><article key={item.request_id} className="rounded-xl border border-white/10 bg-slate-800/70 p-4"><div className="flex flex-wrap items-center justify-between gap-2"><h3 className="font-semibold capitalize">{item.activity_type.replaceAll("_"," ")}</h3><span className="rounded-full bg-slate-900 px-3 py-1 text-xs">{item.status.replaceAll("_"," ")}</span></div><p className="mt-3 text-sm text-slate-300"><strong className="text-rose-200">Block reason:</strong> {item.block_reason || "Not recorded"}</p><p className="mt-2 text-sm text-slate-300"><strong className="text-emerald-200">Unblock reason:</strong> {item.unblock_reason || "Not recorded"}</p><p className="mt-3 text-xs text-slate-500">Blocked: {date(item.blocked_at)} · Unblocked: {date(item.unblocked_at)}{item.unblocked_by ? " · By: "+item.unblocked_by : ""}</p>
                {viewerRole === "examiner" && item.status === "pending" && <div className="mt-4 border-t border-white/10 pt-4">
                  <p className="mb-3 text-xs text-slate-400">Unblocks used for this student and examination: {unblockGrantsUsed} / 3</p>
                  <button type="button" disabled={unblockGrantsUsed >= 3} onClick={() => { setUnblockRequestId(item.request_id); setUnblockReason(""); }} className="rounded-lg bg-emerald-600 px-5 py-2.5 text-sm font-semibold text-white hover:bg-emerald-500 disabled:cursor-not-allowed disabled:opacity-50">{unblockGrantsUsed >= 3 ? "Unblock limit reached" : "Unblock examination"}</button>
                </div>}
              </article>)}</div>}</section>
        </>}
      </div>
      {unblockRequestId !== null && <div role="dialog" aria-modal="true" aria-labelledby="unblock-dialog-title" className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/90 p-4">
        <section className="w-full max-w-lg rounded-2xl border border-emerald-400/30 bg-slate-900 p-6 shadow-2xl">
          <h2 id="unblock-dialog-title" className="text-xl font-bold">Unblock examination</h2>
          <p className="mt-2 text-sm text-slate-300">Enter the reason for allowing this student to continue the examination. This action will be recorded in the proctoring history.</p>
          <label htmlFor="unblock-reason" className="mt-5 block text-sm font-semibold">Reason for unblocking</label>
          <textarea id="unblock-reason" value={unblockReason} onChange={event => setUnblockReason(event.target.value)} maxLength={2000} rows={4} placeholder="Enter the reason..." className="mt-2 w-full rounded-lg border border-white/15 bg-slate-800 p-3 text-sm text-white outline-none focus:border-emerald-400" />
          <p className="mt-1 text-right text-xs text-slate-500">{unblockReason.length} / 2000</p>
          <div className="mt-5 flex flex-wrap justify-end gap-3">
            <button type="button" disabled={unblocking} onClick={() => setUnblockRequestId(null)} className="rounded-lg border border-white/20 px-4 py-2 text-sm hover:bg-white/10 disabled:opacity-50">Cancel</button>
            <button type="button" disabled={unblocking || !unblockReason.trim()} onClick={() => void submitUnblock()} className="rounded-lg bg-emerald-600 px-5 py-2 text-sm font-semibold hover:bg-emerald-500 disabled:cursor-not-allowed disabled:opacity-50">{unblocking ? "Submitting..." : "Submit and unblock"}</button>
          </div>
        </section>
      </div>}
    </main>
  );
}