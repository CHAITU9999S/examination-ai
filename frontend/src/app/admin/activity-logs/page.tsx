"use client";
import { useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import AdminSectionNavigation from "../components/AdminSectionNavigation";
import { formatISTDateTime } from "@/lib/utils";
import { useRouter } from "next/navigation";

const API_URL = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";
type Role = "admin" | "examiner" | "student";
type View = "my" | "admins" | "examiners" | "students";
type Log = {
  id: string; role: Role; actor_user_id: number; actor_name: string;
  actor_email?: string | null; actor_role?: string | null; actor_identity?: string;
  is_current_user?: boolean; target_name: string | null; action: string;
  details: Record<string, unknown>; created_at: string | null;
};
const actionLabel = (value: string) => value.split("_").map(part => part.charAt(0).toUpperCase() + part.slice(1)).join(" ");

export default function AdminActivityLogsPage() {
  const router = useRouter();
  const [logs, setLogs] = useState<Log[]>([]);
  const [view, setView] = useState<View>("my");
  const [search, setSearch] = useState("");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    setLoading(true); setError("");
    const token = localStorage.getItem("examguard_access_token");
    if (!token) { router.replace("/login"); return; }
    try {
      const response = await fetch(`${API_URL}/admin/all-activity-logs`, {
        headers: { Authorization: `Bearer ${token}` }, cache: "no-store",
      });
      if (response.status === 401 || response.status === 403) { router.replace("/login"); return; }
      const data = await response.json().catch(() => []);
      if (!response.ok) throw new Error(data.detail || "Unable to load platform activity.");
      if (!Array.isArray(data)) throw new Error("Invalid activity list returned by server.");
      setLogs(data);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Unable to load activity.");
    } finally { setLoading(false); }
  }, [router]);

  useEffect(() => { void load(); }, [load]);

  const counts = useMemo(() => ({
    my: logs.filter(item => item.is_current_user).length,
    admins: logs.filter(item => item.role === "admin" && !item.is_current_user).length,
    examiners: logs.filter(item => item.role === "examiner").length,
    students: logs.filter(item => item.role === "student").length,
  }), [logs]);

  const shown = useMemo(() => logs
    .filter(item => {
      if (view === "my") return item.is_current_user === true;
      if (view === "admins") return item.role === "admin" && !item.is_current_user;
      if (view === "examiners") return item.role === "examiner";
      return item.role === "student";
    })
    .filter(item => !search.trim() || [
      item.actor_name, item.actor_email || "", item.actor_identity || "", item.role,
      item.action, actionLabel(item.action), item.target_name || "", JSON.stringify(item.details || {}),
    ].some(value => String(value).toLowerCase().includes(search.trim().toLowerCase())))
    .sort((a, b) => new Date(b.created_at || 0).getTime() - new Date(a.created_at || 0).getTime()),
  [logs, view, search]);

  const tabs: { key: View; label: string; count: number }[] = [
    { key: "my", label: "My Activity", count: counts.my },
    { key: "admins", label: "Admin Activity", count: counts.admins },
    { key: "examiners", label: "Examiner Activity", count: counts.examiners },
    { key: "students", label: "Student Activity", count: counts.students },
  ];

  return <main className="min-h-screen bg-slate-950 text-white">
    <header className="border-b border-white/10 bg-slate-900"><div className="mx-auto flex max-w-7xl items-center justify-between gap-4 px-6 py-5">
      <div><Link href="/admin/dashboard" className="text-2xl font-bold">ExamGuard <span className="text-blue-400">AI</span></Link><p className="mt-1 text-sm text-slate-400">Administrator / Activity Logs</p></div>
      <AdminSectionNavigation previousHref="/admin/sections/users" previousLabel="User Management"/>
    </div></header>
    <div className="mx-auto max-w-7xl px-6 py-10">
      <div className="flex flex-wrap items-center justify-between gap-4"><div><h1 className="text-3xl font-bold">Activity Logs</h1><p className="mt-2 text-slate-400">Review actions by each user, grouped by account role.</p></div>
        <button onClick={load} disabled={loading} className="rounded-lg bg-blue-600 px-5 py-2.5 text-sm font-semibold hover:bg-blue-500 disabled:opacity-50">{loading ? "Refreshing..." : "Refresh"}</button>
      </div>
      {error && <div role="alert" className="mt-6 rounded-xl border border-red-500/30 bg-red-500/10 p-4 text-sm text-red-300">{error}</div>}
      <div className="mt-8 grid gap-2 sm:grid-cols-2 lg:grid-cols-4">
        {tabs.map(tab => <button key={tab.key} onClick={() => setView(tab.key)} aria-pressed={view === tab.key}
          className={`rounded-xl border p-4 text-left transition ${view === tab.key ? "border-blue-400 bg-blue-500/15" : "border-white/10 bg-slate-900 hover:bg-slate-800"}`}>
          <span className="block text-sm text-slate-300">{tab.label}</span><span className="mt-2 block text-2xl font-bold">{tab.count}</span>
        </button>)}
      </div>
      <div className="mt-7"><input type="search" value={search} onChange={event => setSearch(event.target.value)}
        placeholder="Search name, email, user ID, action, exam, or details"
        className="w-full rounded-lg border border-white/15 bg-slate-800 px-3 py-2.5 text-sm text-white"/></div>
      <section className="mt-4 rounded-xl border border-white/10 bg-slate-900 p-5">
        <div className="mb-4"><h2 className="text-lg font-semibold">{tabs.find(tab => tab.key === view)?.label}</h2><p className="mt-1 text-sm text-slate-400">Every entry identifies the account that performed the action.</p></div>
        {loading ? <p className="py-12 text-center text-slate-400">Loading platform activity...</p> :
          shown.length === 0 ? <p className="py-12 text-center text-slate-400">{logs.length === 0 ? "No activity has been recorded yet." : "No activity matches this view or search."}</p> :
          <div className="overflow-x-auto"><table className="w-full min-w-[1050px] text-left text-sm">
            <thead><tr className="border-b border-white/10 text-slate-400">{["Date and time", "Performed by", "Role", "Activity", "Target", "Details"].map(label => <th key={label} className="px-4 py-3 font-medium">{label}</th>)}</tr></thead>
            <tbody>{shown.map(log => <tr key={log.id} className="border-b border-white/5 align-top last:border-0">
              <td className="whitespace-nowrap px-4 py-4 text-slate-300">{log.created_at ? formatISTDateTime(log.created_at, "Unknown time") : "Unknown time"}</td>
              <td className="px-4 py-4"><p className="font-semibold">{log.actor_name || "Unknown user"}</p><p className="mt-1 text-xs text-slate-400">{log.actor_email || "Email not recorded"}</p><p className="mt-1 text-xs text-slate-500">User ID: {log.actor_user_id}</p></td>
              <td className="px-4 py-4 capitalize text-cyan-300">{log.actor_role || log.role}</td>
              <td className="px-4 py-4">{actionLabel(log.action)}</td><td className="px-4 py-4 text-slate-300">{log.target_name || "—"}</td>
              <td className="max-w-md px-4 py-4 text-xs text-slate-400"><pre className="whitespace-pre-wrap break-words">{JSON.stringify(log.details || {}, null, 2)}</pre></td>
            </tr>)}</tbody>
          </table></div>}
      </section>
    </div>
  </main>;
}
