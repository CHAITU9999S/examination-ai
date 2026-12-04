"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";

interface SidebarUser {
  id?: number;
  full_name?: string;
  email?: string;
  role?: "student" | "examiner" | "admin";
}
interface NavigationItem { label: string; href: string; icon: string; }
interface SidebarProps { className?: string; onNavigate?: () => void; }

const navigation: Record<string, NavigationItem[]> = {
  admin: [
    { label: "Dashboard", href: "/admin/dashboard", icon: "⌂" },
    { label: "Manage Users", href: "/admin/users", icon: "♙" },
    { label: "Manage Students", href: "/admin/students", icon: "♙" },
    { label: "Manage Admins", href: "/admin/admins", icon: "♧" },
    { label: "Manage Examiners", href: "/admin/examiners", icon: "♧" },
    { label: "Examinations", href: "/staff/examinations", icon: "▤" },
    { label: "Manage Examination", href: "/staff/manage-exams", icon: "▣" },
    { label: "Create Examination", href: "/examiner/exams", icon: "+" },
    { label: "Question Banks", href: "/staff/question-banks", icon: "▤" },
    { label: "Manage Question Bank", href: "/examiner/question-banks", icon: "▣" },
    { label: "Question Library", href: "/examiner/questions", icon: "☷" },
    { label: "Grading", href: "/examiner/grading", icon: "✓" },
    { label: "Result Review & Publication", href: "/examiner/results", icon: "▤" },
    { label: "Proctoring Review", href: "/staff/proctoring", icon: "◉" },
    { label: "Examination Schedules", href: "/admin/schedules", icon: "▦" },
    { label: "Student Performance History", href: "/admin/performance", icon: "▥" },
    { label: "Admin Activity Logs", href: "/admin/activity-logs", icon: "☷" },
    { label: "Account Security", href: "/account/security", icon: "⚿" },
  ],
  examiner: [
    { label: "Dashboard", href: "/examiner/dashboard", icon: "⌂" },
    { label: "Examinations", href: "/staff/examinations", icon: "▤" },
    { label: "Manage Examination", href: "/staff/manage-exams", icon: "▣" },
    { label: "Create Examination", href: "/examiner/exams", icon: "+ " },
    { label: "Question Banks", href: "/staff/question-banks", icon: "▤" },
    { label: "Manage Question Bank", href: "/examiner/question-banks", icon: "▣" },
    { label: "Question Library", href: "/examiner/questions", icon: "☷" },
    { label: "Grading", href: "/examiner/grading", icon: "✓" },
    { label: "Result Review & Publication", href: "/examiner/results", icon: "▤" },
    { label: "Proctoring Review", href: "/staff/proctoring", icon: "◉" },
    { label: "Account Security", href: "/account/security", icon: "⚿" },
  ],
  student: [
    { label: "Dashboard", href: "/student/dashboard", icon: "⌂" },
    { label: "Examinations", href: "/student/exams", icon: "▣" },
    { label: "My Results", href: "/student/results", icon: "▤" },
    { label: "Account Security", href: "/account/security", icon: "⚿" },
  ],
};

export default function Sidebar({ className = "", onNavigate }: SidebarProps) {
  const router = useRouter();
  const pathname = usePathname();
  const [user, setUser] = useState<SidebarUser | null>(null);
  const [mounted, setMounted] = useState(false);

  useEffect(() => {
    setMounted(true);
    const token = localStorage.getItem("examguard_access_token");
    const storedUser = localStorage.getItem("examguard_user");
    if (!token || !storedUser) { setUser(null); return; }
    try { setUser(JSON.parse(storedUser) as SidebarUser); } catch { setUser(null); }
  }, [pathname]);

  function logout() {
    localStorage.removeItem("examguard_access_token");
    localStorage.removeItem("examguard_user");
    setUser(null);
    onNavigate?.();
    router.replace("/login");
  }

  if (!mounted || !user || !user.role || !navigation[user.role]) {
    return (
      <aside className={`eg-sidebar w-full p-5 text-white ${className}`}>
        <p className="font-extrabold tracking-tight">ExamGuard <span className="text-blue-400">AI</span></p>
        {mounted && <><p className="mt-3 text-sm text-slate-400">Please log in to access navigation.</p><Link href="/login" onClick={onNavigate} className="eg-primary-action mt-4">Sign in</Link></>}
      </aside>
    );
  }

  const dashboard = user.role === "admin" ? "/admin/dashboard" : user.role === "examiner" ? "/examiner/dashboard" : "/student/dashboard";
  return (
    <aside className={`eg-sidebar flex w-full flex-col p-4 text-white sm:p-5 ${className}`}>
      <div className="flex items-center gap-3 border-b border-white/10 px-1 pb-5">
        <span className="flex h-10 w-10 items-center justify-center rounded-xl bg-blue-600 text-lg font-black shadow-lg shadow-blue-950/40">E</span>
        <div className="min-w-0"><Link href={dashboard} onClick={onNavigate} className="text-lg font-extrabold tracking-tight">ExamGuard <span className="text-blue-400">AI</span></Link><p className="mt-0.5 text-[10px] font-bold uppercase tracking-[.17em] text-slate-500">{user.role} workspace</p></div>
      </div>
      <div className="flex items-center gap-3 border-b border-white/10 px-1 py-5">
        <div className="flex h-11 w-11 flex-none items-center justify-center rounded-xl border border-blue-300/20 bg-blue-500/15 text-lg font-bold text-blue-200">{(user.full_name || user.email || "U").trim().charAt(0).toUpperCase()}</div>
        <div className="min-w-0"><p className="truncate text-sm font-bold text-slate-100">{user.full_name || "User"}</p><p className="mt-1 truncate text-xs text-slate-400">{user.email || ""}</p></div>
      </div>
      <nav className="flex-1 space-y-1 py-5">
        <p className="mb-3 px-2 text-[10px] font-extrabold uppercase tracking-[.17em] text-slate-500">Workspace menu</p>
        {navigation[user.role].map((item) => {
          const active = pathname === item.href || pathname.startsWith(`${item.href}/`);
          return <Link key={item.href} href={item.href} onClick={onNavigate} aria-current={active ? "page" : undefined} className="eg-sidebar-link"><span className="eg-sidebar-icon" aria-hidden="true">{item.icon}</span><span className="min-w-0 flex-1">{item.label}</span>{active && <span className="h-1.5 w-1.5 rounded-full bg-blue-300" aria-hidden="true" />}</Link>;
        })}
      </nav>
      <div className="border-t border-white/10 pt-4"><button type="button" onClick={logout} className="w-full rounded-xl border border-rose-400/25 bg-rose-500/10 px-4 py-3 text-left text-sm font-bold text-rose-200 transition hover:bg-rose-500/15">↪ <span className="ml-2">Sign out</span></button></div>
    </aside>
  );
}
