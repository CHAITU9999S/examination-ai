"use client";

import { FormEvent, useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";

const API_URL = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";
type Student = { id: number; full_name: string; email: string; department?: string | null; date_of_birth?: string | null; role: "student"; is_active: boolean | null; created_by_user_id?: number | null; created_by_name?: string | null; created_by_role?: string | null };
type RecordItem = { id: string; action: string; details: Record<string, unknown>; created_at: string | null };
type RetainedItem = { session_id: number; exam_id: number; exam_title: string; status: string; started_at: string | null; submitted_at: string | null; result_id: number | null; score: number | null };

export default function ExaminerStudentManagementPage() {
  const router = useRouter();
  const [students, setStudents] = useState<Student[]>([]);
  const [currentUserId, setCurrentUserId] = useState<number | null>(null);
  const [search, setSearch] = useState("");
  const [sort, setSort] = useState("name");
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState<number | null>(null);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [showCreate, setShowCreate] = useState(false);
  const [form, setForm] = useState({ full_name: "", email: "", department: "", password: "", confirm: "" });
  const [selected, setSelected] = useState<Student | null>(null);
  const [panel, setPanel] = useState<"activity" | "retained" | null>(null);
  const [activity, setActivity] = useState<RecordItem[]>([]);
  const [retained, setRetained] = useState<RetainedItem[]>([]);

  const headers = useCallback(() => {
    const token = localStorage.getItem("examguard_access_token");
    if (!token) { router.replace("/login"); return null; }
    return { Authorization: `Bearer ${token}`, "Content-Type": "application/json" };
  }, [router]);

  const load = useCallback(async () => {
    setLoading(true); setError("");
    try {
      const h = headers(); if (!h) return;
      const me = await fetch(`${API_URL}/users/me`, { headers: h, cache: "no-store" });
      if (!me.ok) throw new Error("Unable to verify your account.");
      const account = await me.json();
      if (account.role !== "examiner") { router.replace("/login"); return; }
      setCurrentUserId(Number(account.id));
      const response = await fetch(`${API_URL}/admin/examiner/students`, { headers: h, cache: "no-store" });
      const data = await response.json().catch(() => []);
      if (!response.ok) throw new Error(data.detail || "Unable to load student accounts.");
      setStudents(Array.isArray(data) ? data : []);
    } catch (e) { setError(e instanceof Error ? e.message : "Unable to load students."); }
    finally { setLoading(false); }
  }, [headers, router]);
  useEffect(() => { void load(); }, [load]);

  const visible = students.filter(s => [s.full_name, s.email, s.department].some(v => String(v || "").toLowerCase().includes(search.toLowerCase())))
    .sort((a,b) => sort === "name" ? a.full_name.localeCompare(b.full_name) : sort === "department" ? String(a.department || "").localeCompare(String(b.department || "")) : Number(Boolean(b.is_active))-Number(Boolean(a.is_active)));

  async function createStudent(e: FormEvent<HTMLFormElement>) {
    e.preventDefault(); setError(""); setMessage("");
    if (form.password.length < 8) { setError("Password must contain at least 8 characters."); return; }
    if (form.password !== form.confirm) { setError("Passwords do not match."); return; }
    const h = headers(); if (!h) return;
    setBusy(-1);
    try {
      const r = await fetch(`${API_URL}/admin/examiner/students`, { method: "POST", headers: h, body: JSON.stringify({
        full_name: form.full_name.trim(), email: form.email.trim(), department: form.department.trim() || null, password: form.password, role: "student"
      })});
      const d = await r.json().catch(() => ({})); if (!r.ok) throw new Error(d.detail || "Unable to create student.");
      setMessage("Student account created successfully."); setForm({full_name:"",email:"",department:"",password:"",confirm:""}); setShowCreate(false); await load();
    } catch(e) { setError(e instanceof Error ? e.message : "Unable to create student."); } finally { setBusy(null); }
  }

  async function toggleStatus(student: Student) {
    const next = student.is_active !== true;
    if (!window.confirm(`${next ? "Activate" : "Deactivate"} ${student.full_name}'s account?`)) return;
    const h = headers(); if (!h) return; setBusy(student.id); setError(""); setMessage("");
    try {
      const r = await fetch(`${API_URL}/admin/examiner/students/${student.id}/status`, {method:"PATCH",headers:h,body:JSON.stringify({is_active:next})});
      const d = await r.json().catch(() => ({})); if (!r.ok) throw new Error(d.detail || "Unable to update status.");
      setMessage(`Student account ${next ? "activated" : "deactivated"}.`); await load();
    } catch(e) { setError(e instanceof Error ? e.message : "Unable to update status."); } finally { setBusy(null); }
  }

  async function deleteStudent(student: Student) {
    if (!window.confirm(`Delete ${student.full_name} (${student.email})? Completed examination history and results will be retained for review; the account will be anonymized and cannot log in.`)) return;
    const h = headers(); if (!h) return; setBusy(student.id); setError(""); setMessage("");
    try {
      const r = await fetch(`${API_URL}/admin/examiner/students/${student.id}`, {method:"DELETE",headers:h});
      const d = await r.json().catch(() => ({})); if (!r.ok) throw new Error(d.detail || "Unable to delete student.");
      setMessage(d.message || "Student account deleted."); await load();
    } catch(e) { setError(e instanceof Error ? e.message : "Unable to delete student."); } finally { setBusy(null); }
  }

  async function deleteRetainedRecord(item: RetainedItem) {
    if (!selected) return;
    if (!window.confirm(`Permanently delete the retained submission for "${item.exam_title}" (session #${item.session_id})? This also deletes its answers, result and related examination history.`)) return;
    const h = headers(); if (!h) return; setBusy(item.session_id); setError(""); setMessage("");
    try {
      const r = await fetch(`${API_URL}/admin/examiner/students/${selected.id}/retained-data/${item.session_id}`, {method:"DELETE",headers:h});
      const d = await r.json().catch(() => ({})); if (!r.ok) throw new Error(d.detail || "Unable to delete retained data.");
      setMessage(d.message || "Retained examination record deleted.");
      await openRecords(selected, "retained");
    } catch(e) { setError(e instanceof Error ? e.message : "Unable to delete retained data."); }
    finally { setBusy(null); }
  }

  async function openRecords(student: Student, kind: "activity" | "retained") {
    const h = headers(); if (!h) return; setSelected(student); setPanel(kind); setError("");
    try {
      const r = await fetch(`${API_URL}/admin/examiner/students/${student.id}/${kind}`, {headers:h,cache:"no-store"});
      const d = await r.json().catch(() => ({})); if (!r.ok) throw new Error(d.detail || "Unable to load student records.");
      if (kind === "activity") setActivity(d.items || []); else setRetained(d.items || []);
    } catch(e) { setError(e instanceof Error ? e.message : "Unable to load records."); }
  }

  return <main className="eg-workspace eg-examiner-workspace min-h-screen bg-slate-950 text-white">
    <header className="eg-workspace-header"><div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-4 px-6 py-5">
      <div><Link href="/examiner/dashboard" className="text-2xl font-bold">ExamGuard <span className="text-teal-300">AI</span></Link><p className="mt-1 text-sm text-slate-400">Examiner / Student Management</p></div>
      <Link href="/examiner/dashboard" className="rounded-lg border border-white/15 px-4 py-2 text-sm">Back to Dashboard</Link>
    </div></header>
    <div className="mx-auto max-w-7xl px-6 py-10">
      <section className="eg-workspace-hero mb-8"><p className="eg-role-kicker">INSTITUTION-WIDE STUDENT ACCOUNTS</p><h1 className="eg-workspace-title">Student Management</h1><p className="eg-workspace-subtitle">Create, activate, deactivate, and delete student accounts across the institution. Review each student's activity and retained examination records.</p></section>
      {error && <div role="alert" className="mb-5 rounded-xl border border-red-500/30 bg-red-500/10 p-4 text-sm text-red-300">{error}</div>}
      {message && <div role="status" className="mb-5 rounded-xl border border-emerald-500/30 bg-emerald-500/10 p-4 text-sm text-emerald-300">{message}</div>}
      <section className="rounded-xl border border-white/10 bg-slate-900/80 p-5">
        <div className="flex flex-wrap items-center justify-between gap-3"><div><h2 className="text-lg font-bold">All Student Accounts</h2><p className="mt-1 text-sm text-slate-400">{visible.length} student account(s)</p></div>
          <div className="flex flex-wrap gap-2"><button onClick={() => setShowCreate(v=>!v)} className="rounded-lg bg-blue-600 px-5 py-2.5 text-sm font-semibold text-white transition hover:bg-blue-500 disabled:cursor-not-allowed disabled:opacity-60">{showCreate ? "Close Form" : "Create Student"}</button><button onClick={() => void load()} disabled={loading} className="rounded-lg border border-white/15 px-4 py-2 text-sm disabled:opacity-50">Refresh</button></div></div>
        {showCreate && <form onSubmit={createStudent} className="mt-5 grid gap-4 rounded-xl border border-white/10 bg-slate-900 p-5 sm:grid-cols-2">
          <label className="text-sm text-slate-300">Full name<input required minLength={2} maxLength={150} value={form.full_name} onChange={e=>setForm({...form,full_name:e.target.value})} className="mt-2 w-full rounded-lg border border-slate-700 bg-slate-800 px-3 py-2.5 text-white"/></label>
          <label className="text-sm text-slate-300">Email<input required type="email" value={form.email} onChange={e=>setForm({...form,email:e.target.value})} className="mt-2 w-full rounded-lg border border-slate-700 bg-slate-800 px-3 py-2.5 text-white"/></label>
          <label className="text-sm text-slate-300">Department (optional)<input value={form.department} onChange={e=>setForm({...form,department:e.target.value})} className="mt-2 w-full rounded-lg border border-slate-700 bg-slate-800 px-3 py-2.5 text-white"/></label>
          <span/>
          <label className="text-sm text-slate-300">Password<input required type="password" minLength={8} value={form.password} onChange={e=>setForm({...form,password:e.target.value})} className="mt-2 w-full rounded-lg border border-slate-700 bg-slate-800 px-3 py-2.5 text-white"/></label>
          <label className="text-sm text-slate-300">Confirm password<input required type="password" minLength={8} value={form.confirm} onChange={e=>setForm({...form,confirm:e.target.value})} className="mt-2 w-full rounded-lg border border-slate-700 bg-slate-800 px-3 py-2.5 text-white"/></label>
          <div className="sm:col-span-2"><button disabled={busy === -1} className="rounded-lg bg-blue-600 px-5 py-2.5 text-sm font-semibold text-white transition hover:bg-blue-500 disabled:cursor-not-allowed disabled:opacity-60">{busy === -1 ? "Creating..." : "Create Student Account"}</button></div>
        </form>}
        <div className="mt-5 flex flex-wrap gap-3"><input type="search" value={search} onChange={e=>setSearch(e.target.value)} placeholder="Search name, email, department" className="min-w-64 flex-1 rounded-lg border border-slate-700 bg-slate-800 px-3 py-2 text-sm text-white"/><select value={sort} onChange={e=>setSort(e.target.value)} className="rounded-lg border border-slate-700 bg-slate-800 px-3 py-2 text-sm text-white"><option value="name">Name A–Z</option><option value="department">Department</option><option value="status">Status</option></select></div>
        {loading ? <p className="py-12 text-center text-slate-400">Loading students...</p> : visible.length === 0 ? <p className="py-12 text-center text-slate-400">No student accounts found.</p> :
          <div className="mt-5 overflow-x-auto"><table className="w-full min-w-[1100px] text-left text-sm"><thead><tr className="border-b border-white/10 text-slate-400"><th className="p-3">Student</th><th className="p-3">Created By</th><th className="p-3">Department</th><th className="p-3">Status</th><th className="p-3">Account Actions</th><th className="p-3">Student Records</th></tr></thead><tbody>
            {visible.map(s=><tr key={s.id} className="border-b border-white/5"><td className="p-3"><p className="font-semibold">{s.full_name}</p><p className="mt-1 text-xs text-slate-400">{s.email}</p><p className="mt-1 text-xs text-slate-500">ID: {s.id} · DOB: {s.date_of_birth || "Not provided"}</p></td><td className="p-3 text-slate-300"><p className="font-medium">{s.created_by_user_id === currentUserId ? "You" : s.created_by_name || "System / Initial Setup"}</p>{s.created_by_user_id !== currentUserId && s.created_by_role && <p className="mt-1 text-xs capitalize text-slate-400">{s.created_by_role}</p>}</td><td className="p-3 text-slate-300">{s.department || "—"}</td><td className="p-3"><span className={s.is_active ? "rounded-full bg-emerald-500/10 px-3 py-1 text-xs text-emerald-300" : "rounded-full bg-slate-700 px-3 py-1 text-xs text-slate-300"}>{s.is_active ? "Active" : "Inactive"}</span></td><td className="p-3"><div className="flex flex-wrap gap-2"><button disabled={busy===s.id} onClick={()=>void toggleStatus(s)} className="rounded-lg border border-blue-400/30 px-3 py-2 text-xs font-semibold text-blue-300 transition hover:bg-blue-500/10 disabled:opacity-50">{s.is_active ? "Deactivate" : "Activate"}</button><button disabled={busy===s.id} onClick={()=>void deleteStudent(s)} className="rounded-lg border border-red-400/30 px-3 py-2 text-xs font-semibold text-red-300 transition hover:bg-red-500/10 disabled:opacity-50">Delete</button></div></td><td className="p-3"><div className="flex flex-wrap gap-2"><button onClick={()=>void openRecords(s,"activity")} className="rounded-lg border border-blue-400/30 px-3 py-2 text-xs font-semibold text-blue-300 transition hover:bg-blue-500/10">Activity Logs</button><button onClick={()=>void openRecords(s,"retained")} className="rounded-lg border border-blue-400/30 px-3 py-2 text-xs font-semibold text-blue-300 transition hover:bg-blue-500/10">Retained Data</button></div></td></tr>)}
          </tbody></table></div>}
      </section>
      {panel && selected && <section className="mt-6 rounded-xl border border-white/10 bg-slate-900/80 p-5"><div className="flex flex-wrap items-center justify-between gap-3"><div><h2 className="text-lg font-bold">{panel === "activity" ? "Student Activity Logs" : "Student Retained Data"}</h2><p className="text-sm text-slate-400">{selected.full_name}</p></div><button onClick={()=>setPanel(null)} className="rounded-lg border border-white/15 px-3 py-2 text-sm">Close</button></div>
        {panel === "activity" ? activity.length === 0 ? <p className="py-8 text-sm text-slate-400">No recorded activity found.</p> : <div className="mt-4 space-y-3">{activity.map(item=><article key={item.id} className="rounded-lg border border-white/10 bg-slate-950/60 p-3"><div className="flex flex-wrap justify-between gap-2"><p className="font-semibold text-cyan-200">{item.action.replaceAll("_"," ")}</p><time className="text-xs text-slate-500">{item.created_at ? new Date(item.created_at).toLocaleString() : "—"}</time></div><p className="mt-1 text-xs text-slate-400">{JSON.stringify(item.details)}</p></article>)}</div> :
        retained.length === 0 ? <p className="py-8 text-sm text-slate-400">No completed retained records found.</p> : <div className="mt-4 overflow-x-auto"><table className="w-full min-w-[650px] text-left text-sm"><thead><tr className="text-slate-400"><th className="p-3">Examination</th><th className="p-3">Session</th><th className="p-3">Status</th><th className="p-3">Submitted</th><th className="p-3">Result</th><th className="p-3">Actions</th></tr></thead><tbody>{retained.map(item=><tr key={item.session_id} className="border-t border-white/10"><td className="p-3">{item.exam_title}</td><td className="p-3">#{item.session_id}</td><td className="p-3">{item.status}</td><td className="p-3">{item.submitted_at ? new Date(item.submitted_at).toLocaleString() : "—"}</td><td className="p-3">{item.score ?? (item.result_id ? `Result #${item.result_id}` : "—")}</td><td className="p-3"><button disabled={busy===item.session_id} onClick={()=>void deleteRetainedRecord(item)} className="rounded border border-red-400/30 px-2.5 py-2 text-xs text-red-300 disabled:opacity-50">{busy===item.session_id ? "Deleting..." : "Delete retained data"}</button></td></tr>)}</tbody></table></div>}
      </section>}
    </div>
  </main>;
}
