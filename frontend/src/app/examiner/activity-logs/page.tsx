"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { formatISTDateTime } from "@/lib/utils";

const API_URL = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";
type Role = "examiner" | "student";
type Log = { id: string; role: Role; actor_user_id: number; actor_name: string; target_name: string | null; action: string; details: Record<string, unknown>; created_at: string | null };
const actionLabel = (value: string) => value.split("_").map(part => part.charAt(0).toUpperCase() + part.slice(1)).join(" ");

export default function ExaminerActivityLogsPage() {
  const router = useRouter();
  const [logs, setLogs] = useState<Log[]>([]);
  const [role, setRole] = useState<"all" | Role>("all");
  const [search, setSearch] = useState("");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    setLoading(true);
    setError("");
    const token = localStorage.getItem("examguard_access_token");
    if (!token) { router.replace("/login"); return; }
    try {
      const response = await fetch(`${API_URL}/admin/examiner/activity-logs`, { headers: { Authorization: `Bearer ${token}` }, cache: "no-store" });
      if (response.status === 401 || response.status === 403) { router.replace("/login"); return; }
      const data = await response.json().catch(() => []);
      if (!response.ok) throw new Error(data.detail || "Unable to load activity logs.");
      if (!Array.isArray(data)) throw new Error("Invalid activity list returned by server.");
      setLogs(data);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Unable to load activity logs.");
    } finally { setLoading(false); }
  }, [router]);

  useEffect(() => { void load(); }, [load]);
  const shown = useMemo(() => logs
    .filter(item => role === "all" || item.role === role)
    .filter(item => !search.trim() || [item.actor_name, item.role, item.action, actionLabel(item.action), item.target_name || "", JSON.stringify(item.details || {})].some(value => String(value).toLowerCase().includes(search.trim().toLowerCase())))
    .sort((a, b) => new Date(b.created_at || 0).getTime() - new Date(a.created_at || 0).getTime()), [logs, role, search]);

  return <main className="min-h-screen bg-slate-950 text-white">
    <header className="border-b border-white/10 bg-slate-900"><div className="mx-auto flex max-w-7xl items-center justify-between gap-4 px-6 py-5"><div><Link href="/examiner/dashboard" className="text-2xl font-bold">ExamGuard <span className="text-blue-400">AI</span></Link><p className="mt-1 text-sm text-slate-400">Examiner / Activity Logs</p></div><Link href="/examiner/dashboard" className="rounded-lg border border-white/20 px-4 py-2 text-sm hover:bg-white/10">← Dashboard</Link></div></header>
    <div className="mx-auto max-w-7xl px-6 py-10">
      <div className="flex flex-wrap items-center justify-between gap-4"><div><h1 className="text-3xl font-bold">Activity Logs</h1><p className="mt-2 text-slate-400">Your recorded actions and student activity in examinations created by your account.</p></div><button onClick={load} disabled={loading} className="rounded-lg bg-blue-600 px-5 py-2.5 text-sm font-semibold hover:bg-blue-500 disabled:opacity-50">{loading ? "Refreshing..." : "Refresh"}</button></div>
      <div className="mt-7 grid gap-3 sm:grid-cols-2"><article className="rounded-xl border border-white/10 bg-slate-900 p-4"><p className="text-sm text-slate-400">Your activity</p><p className="mt-2 text-2xl font-bold text-cyan-300">{logs.filter(item => item.role === "examiner").length}</p></article><article className="rounded-xl border border-white/10 bg-slate-900 p-4"><p className="text-sm text-slate-400">Student activity</p><p className="mt-2 text-2xl font-bold text-emerald-300">{logs.filter(item => item.role === "student").length}</p></article></div>
      {error && <div role="alert" className="mt-6 rounded-xl border border-red-500/30 bg-red-500/10 p-4 text-sm text-red-300">{error}</div>}
      <div className="mt-8 flex flex-wrap gap-3"><input type="search" value={search} onChange={event => setSearch(event.target.value)} placeholder="Search user, action, exam, or details" className="min-w-[240px] flex-1 rounded-lg border border-white/15 bg-slate-800 px-3 py-2 text-sm text-white" /><select value={role} onChange={event => setRole(event.target.value as "all" | Role)} className="rounded-lg border border-white/15 bg-slate-800 px-3 py-2 text-sm text-white"><option value="all">All activity</option><option value="examiner">My activity</option><option value="student">Student activity</option></select></div>
      <section className="mt-4 rounded-xl border border-white/10 bg-slate-900 p-5">{loading ? <p className="py-12 text-center text-slate-400">Loading activity...</p> : shown.length === 0 ? <p className="py-12 text-center text-slate-400">{logs.length === 0 ? "No activity has been recorded yet." : "No activity matches your filters."}</p> : <div className="overflow-x-auto"><table className="w-full min-w-[900px] text-left text-sm"><thead><tr className="border-b border-white/10 text-slate-400">{["Date and time", "Role", "User", "Activity", "Target", "Details"].map(label => <th key={label} className="px-4 py-3 font-medium">{label}</th>)}</tr></thead><tbody>{shown.map(log => <tr key={log.id} className="border-b border-white/5 align-top last:border-0"><td className="whitespace-nowrap px-4 py-4 text-slate-300">{log.created_at ? formatISTDateTime(log.created_at, "Unknown time") : "Unknown time"}</td><td className="px-4 py-4 capitalize text-cyan-300">{log.role}</td><td className="px-4 py-4"><p className="font-semibold">{log.actor_name}</p><p className="mt-1 text-xs text-slate-400">{log.actor_email || "Email not recorded"}</p><p className="mt-1 text-xs text-slate-500">User ID: {log.actor_user_id}</p></td><td className="px-4 py-4">{actionLabel(log.action)}</td><td className="px-4 py-4 text-slate-300">{log.target_name || "—"}</td><td className="max-w-md px-4 py-4 text-xs text-slate-400"><pre className="whitespace-pre-wrap break-words">{JSON.stringify(log.details || {}, null, 2)}</pre></td></tr>)}</tbody></table></div>}</section>
    </div>
  </main>;
}
