"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";

const API_URL = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

type RequestItem = {
  id: number;
  exam_id: number;
  exam_title: string;
  student_id: number;
  student_name: string;
  student_email: string;
  creator_name?: string | null;
  activity_type: string;
  reason: string;
  event_details: Record<string, unknown>;
  status: "pending" | "access_given" | "access_denied" | "exam_expired" | "permanently_blocked";
  decision_reason?: string | null;
  created_at?: string | null;
  decided_at?: string | null;
  unblock_grants_used: number;
  maximum_unblock_grants: number;
  ai_suggestion?: { recommendation: "grant" | "deny"; explanation: string; evidence_considered: string[]; model?: string } | null;
  events: Array<{event_type: string; description?: string | null; created_at?: string | null; suspicion_points?: number; cumulative_suspicion_score?: number; gaze_data?: Record<string, unknown> | null; snapshot_data?: string | null}>;
};

const tabs = [
  { key: "pending", label: "Pending" },
  { key: "access_given", label: "Access Given" },
  { key: "closed", label: "Denied / Expired / Permanently Blocked" },
] as const;

export default function UnblockExamsPage() {
  const [items, setItems] = useState<RequestItem[]>([]);
  const [dashboardHref, setDashboardHref] = useState("/examiner/dashboard");
  const [role, setRole] = useState<"admin" | "examiner" | null>(null);
  const [tab, setTab] = useState<(typeof tabs)[number]["key"]>("pending");
  const [loading, setLoading] = useState(true);
  const [busyId, setBusyId] = useState<number | null>(null);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");

  const load = useCallback(async () => {
    const token = localStorage.getItem("examguard_access_token");
    if (!token) {
      setError("Please sign in again to review unblock requests.");
      setLoading(false);
      return;
    }
    try {
      setError("");
      const profileResponse = await fetch(`${API_URL}/users/me`, {
        headers: { Authorization: `Bearer ${token}` },
        cache: "no-store",
      });
      if (profileResponse.ok) {
        const profile = await profileResponse.json();
        setRole(profile.role === "admin" || profile.role === "examiner" ? profile.role : null);
        setDashboardHref(profile.role === "admin" ? "/admin/dashboard" : "/examiner/dashboard");
      }
      const response = await fetch(`${API_URL}/unblock-requests`, {
        headers: { Authorization: `Bearer ${token}` },
        cache: "no-store",
      });
      const data = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(data.detail || "Unable to load unblock requests.");
      setItems(data.requests || []);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Unable to load unblock requests.");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { void load(); }, [load]);

  const visible = useMemo(() => items.filter((item) => {
    if (tab === "closed") return item.status === "access_denied" || item.status === "exam_expired" || item.status === "permanently_blocked";
    return item.status === tab;
  }), [items, tab]);

  async function generateSuggestion(item: RequestItem) {
    const token = localStorage.getItem("examguard_access_token");
    if (!token) return setError("Please sign in again.");
    setBusyId(item.id);
    setError("");
    try {
      const response = await fetch(`${API_URL}/unblock-requests/${item.id}/ai-suggestion`, {
        method: "POST",
        headers: { Authorization: `Bearer ${token}` },
      });
      const data = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(data.detail || "Unable to generate the AI suggestion.");
      setItems((current) => current.map((entry) => entry.id === item.id ? { ...entry, ai_suggestion: data } : entry));
    } catch (e) {
      setError(e instanceof Error ? e.message : "Unable to generate the AI suggestion.");
    } finally {
      setBusyId(null);
    }
  }

  async function decide(item: RequestItem, decision: "grant" | "deny") {
    const token = localStorage.getItem("examguard_access_token");
    if (!token) return setError("Please sign in again.");
    const reason = window.prompt(decision === "grant" ? "Required reason for granting access:" : "Required reason for denying access:");
    if (reason === null) return;
    if (!reason.trim()) {
      setError("A reason is required for every unblock decision.");
      return;
    }
    setBusyId(item.id);
    setError("");
    setMessage("");
    try {
      const response = await fetch(`${API_URL}/unblock-requests/${item.id}/decision`, {
        method: "POST",
        headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" },
        body: JSON.stringify({ decision, reason }),
      });
      const data = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(data.detail || "Unable to save the decision.");
      setMessage(data.message || "Decision saved.");
      await load();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Unable to save the decision.");
    } finally {
      setBusyId(null);
    }
  }

  return (
    <main className="eg-shared-operations min-h-screen px-4 py-8 text-white sm:px-6">
      <div className="mx-auto max-w-7xl">
        <header className="mb-8 flex flex-wrap items-center justify-between gap-4">
          <div>
            <Link href={dashboardHref} className="text-sm text-cyan-300 hover:underline">← Dashboard</Link>
            <h1 className="mt-3 text-3xl font-bold">Manage Examination Access</h1>
            <p className="mt-2 text-slate-400">{role === "admin" ? "View block requests, examination evidence, and the examiner’s recorded access decisions." : "Review blocked attempts for examinations created by your account, examine the event history, and decide whether the student can resume."}</p>
          </div>
          <button onClick={() => void load()} className="rounded-lg border border-white/20 px-4 py-2 text-sm hover:bg-white/10">Refresh</button>
        </header>

        {error && <div role="alert" className="mb-5 rounded-xl border border-red-500/30 bg-red-500/10 p-4 text-red-200">{error}</div>}
        {message && <div role="status" className="mb-5 rounded-xl border border-emerald-500/30 bg-emerald-500/10 p-4 text-emerald-200">{message}</div>}

        <div className="mb-6 flex flex-wrap gap-2">
          {tabs.map((item) => {
            const count = item.key === "closed"
              ? items.filter((x) => x.status === "access_denied" || x.status === "exam_expired").length
              : items.filter((x) => x.status === item.key).length;
            return <button key={item.key} onClick={() => setTab(item.key)} className={`rounded-lg px-4 py-2 text-sm font-semibold ${tab === item.key ? "bg-cyan-600 text-white" : "border border-white/15 bg-slate-900 text-slate-300 hover:bg-slate-800"}`}>{item.label} ({count})</button>;
          })}
        </div>

        {loading ? <p className="py-12 text-center text-slate-400">Loading unblock requests…</p> : visible.length === 0 ? (
          <div className="rounded-2xl border border-white/10 bg-slate-900 p-10 text-center text-slate-400">No requests in this section.</div>
        ) : <div className="space-y-5">
          {visible.map((item) => (
            <article key={item.id} className="eg-shared-panel p-5 sm:p-6">
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div>
                  <p className="text-xs uppercase tracking-wide text-amber-300">{item.activity_type.replaceAll("_", " ")}</p>
                  <h2 className="mt-1 text-xl font-semibold">{item.exam_title}</h2>
                  <p className="mt-1 text-sm text-slate-400">{item.student_name} · {item.student_email}</p>
                </div>
                <span className="rounded-full border border-white/15 px-3 py-1 text-xs capitalize text-slate-200">{item.status.replaceAll("_", " ")}</span>
              </div>
              <div className="mt-5 grid gap-4 md:grid-cols-2">
                <section className="rounded-xl bg-slate-800/70 p-4">
                  <h3 className="font-semibold">Block reason</h3>
                  <p className="mt-2 text-sm text-slate-300">{item.reason}</p>
                  <p className="mt-2 text-xs text-slate-400">Triggered: {item.created_at ? new Date(item.created_at).toLocaleString() : "Not available"}</p>
                  <p className="mt-1 text-xs text-slate-400">Unblock grants used: {item.unblock_grants_used} / {item.maximum_unblock_grants}</p>
                </section>
                <section className="rounded-xl border border-cyan-500/20 bg-cyan-500/5 p-4">
                  <h3 className="font-semibold text-cyan-200">AI review suggestion</h3>
                  {item.ai_suggestion ? <>
                    <p className="mt-2 text-sm font-semibold uppercase text-cyan-200">Recommendation: {item.ai_suggestion.recommendation}</p>
                    <p className="mt-2 text-sm text-slate-300">{item.ai_suggestion.explanation}</p>
                    {item.ai_suggestion.evidence_considered?.length > 0 && <ul className="mt-2 list-disc space-y-1 pl-5 text-xs text-slate-400">{item.ai_suggestion.evidence_considered.map((point, index) => <li key={index}>{point}</li>)}</ul>}
                    <p className="mt-2 text-xs text-slate-500">Model: {item.ai_suggestion.model || "Configured AI model"}</p>
                  </> : role === "examiner" ? <button disabled={busyId === item.id} onClick={() => void generateSuggestion(item)} className="mt-3 rounded-lg border border-cyan-400/40 px-3 py-2 text-sm text-cyan-200 hover:bg-cyan-500/10 disabled:opacity-50">{busyId === item.id ? "Generating…" : "Generate AI suggestion"}</button> : <p className="mt-3 text-sm text-slate-400">AI suggestions are available to the examination creator.</p>}
                  <p className="mt-2 text-xs text-slate-500">Advisory only. The examination creator makes the final decision.</p>
                </section>
              </div>
              <details className="mt-4 rounded-xl border border-white/10 p-4">
                <summary className="cursor-pointer font-semibold">Complete proctoring report ({item.events.length} events)</summary>
                <div className="mt-4 space-y-3">
                  {item.events.map((event, index) => <div key={index} className="border-l-2 border-cyan-500/50 pl-3">
                    <p className="text-sm font-medium">{event.event_type.replaceAll("_", " ")}</p>
                    <p className="text-xs text-slate-400">{event.created_at ? new Date(event.created_at).toLocaleString() : "Time unavailable"} · Suspicion points: {event.suspicion_points ?? 0}</p>
                    {event.description && <p className="mt-1 text-sm text-slate-300">{event.description}</p>}
                    {event.gaze_data && <pre className="mt-2 overflow-x-auto rounded bg-slate-950 p-2 text-xs text-slate-400">{JSON.stringify(event.gaze_data, null, 2)}</pre>}
                    {event.snapshot_data && <img src={event.snapshot_data} alt="Recorded proctoring evidence" className="mt-2 max-h-48 rounded-lg border border-white/10" />}
                  </div>)}
                </div>
              </details>
              {item.decision_reason && <p className="mt-3 text-sm text-slate-400">Unblocker's reason: {item.decision_reason}</p>}
              {role === "examiner" && item.status === "pending" && <div className="mt-5 flex flex-wrap gap-3">
                <button disabled={busyId === item.id || item.unblock_grants_used >= 3} onClick={() => void decide(item, "grant")} className="rounded-lg bg-emerald-600 px-5 py-2.5 text-sm font-semibold hover:bg-emerald-500 disabled:cursor-not-allowed disabled:opacity-50">Grant access</button>
                <button disabled={busyId === item.id} onClick={() => void decide(item, "deny")} className="rounded-lg border border-red-400/40 px-5 py-2.5 text-sm font-semibold text-red-200 hover:bg-red-500/10 disabled:opacity-50">Deny access</button>
              </div>}
            </article>
          ))}
        </div>}
      </div>
    </main>
  );
}
