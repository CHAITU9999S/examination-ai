"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";

type Crumb = { href: string; label: string };
type Breadcrumbs = { ancestors: Crumb[]; current: string };
type GlobalProgress = { visible: boolean; percent: number; label: string; complete: boolean; failed: boolean };
function progressLabel(url: string, method: string) {
  if (url.includes("/generate-from-pdf")) return "Analysing PDF and generating questions";
  if (method === "DELETE") return "Deleting the selected item";
  if (url.includes("/upload") || url.includes("/pdf")) return "Uploading or processing your file";
  if (url.includes("/submit")) return "Submitting your examination";
  if (url.includes("/question")) return "Adding or updating questions";
  if (url.includes("/report") || url.includes("/result")) return "Preparing examination reports";
  if (method === "POST" && url.includes("/exam")) return "Saving examination details";
  if (method === "POST" || method === "PUT" || method === "PATCH") return "Saving your changes";
  return "Processing your request";
}
const hiddenProgress: GlobalProgress = { visible: false, percent: 0, label: "Loading your workspace", complete: false, failed: false };

const ADMIN_USERS: Crumb = { href: "/admin/sections/users", label: "Users" };
const ADMIN_EXAMS: Crumb = { href: "/admin/sections/examinations", label: "Examinations" };
const ADMIN_BANKS: Crumb = { href: "/admin/sections/question-banks", label: "Question Bank" };
const EXAMINER_EXAMS: Crumb = { href: "/admin/sections/examinations", label: "Examinations" };
const EXAMINER_BANKS: Crumb = { href: "/admin/sections/question-banks", label: "Question Bank" };

const adminSectionLabels: Record<string, string> = {
  users: "Users",
  admins: "Admins",
  examiners: "Examiners",
  students: "Students",
  "question-banks": "Question Bank",
  examinations: "Examinations",
};

function adminBreadcrumbs(pathname: string, routeQuery: { scope: string; returnTo: string }): Breadcrumbs | null {
  const sectionMatch = pathname.match(/^\/admin\/sections\/([^/]+)$/);
  if (sectionMatch) {
    const section = sectionMatch[1];
    const label = adminSectionLabels[section];
    if (!label) return null;
    const ancestors = ["admins", "examiners", "students"].includes(section) ? [ADMIN_USERS] : [];
    return { ancestors, current: label };
  }

  if (pathname === "/admin/users") return { ancestors: [ADMIN_USERS], current: "User Management" };
  if (pathname === "/admin/admins") return { ancestors: [ADMIN_USERS, { href: "/admin/sections/admins", label: "Admins" }], current: "Admin Management" };
  if (pathname === "/admin/activity-logs") return { ancestors: [ADMIN_USERS, { href: "/admin/sections/admins", label: "Admins" }], current: "Admin Activity Logs" };
  if (pathname === "/admin/retained-data") return { ancestors: [ADMIN_USERS, { href: "/admin/sections/admins", label: "Admins" }, { href: "/admin/admins", label: "Admin Management" }], current: "Retained Data" };
  if (pathname === "/admin/examiners") return { ancestors: [ADMIN_USERS, { href: "/admin/sections/examiners", label: "Examiners" }], current: "Examiner Management" };
  if (pathname === "/admin/examiner-activity-logs") return { ancestors: [ADMIN_USERS, { href: "/admin/sections/examiners", label: "Examiners" }], current: "Examiner Activity Logs" };
  if (pathname === "/admin/students") return { ancestors: [ADMIN_USERS, { href: "/admin/sections/students", label: "Students" }], current: "Student Management" };
  if (pathname === "/admin/schedules") return { ancestors: [ADMIN_USERS, { href: "/admin/sections/students", label: "Students" }], current: "Student Schedule" };
  if (pathname === "/admin/performance") return { ancestors: [ADMIN_USERS, { href: "/admin/sections/students", label: "Students" }], current: "Student Tracking" };
  if (pathname === "/admin/student-performance") return { ancestors: [ADMIN_USERS, { href: "/admin/sections/students", label: "Students" }], current: "Student Performance" };
  const studentExaminations = pathname.match(/^\/admin\/student-examinations\/(\d+)$/);
  if (studentExaminations) {
    if (routeQuery.scope === "schedule") {
      return { ancestors: [ADMIN_USERS, { href: "/admin/sections/students", label: "Students" }, { href: "/admin/schedules", label: "Student Schedule" }], current: "Student Examinations" };
    }
    if (routeQuery.scope === "global") {
      return { ancestors: [ADMIN_USERS, { href: "/admin/sections/students", label: "Students" }, { href: "/admin/student-performance", label: "Student Performance" }], current: "Student Examinations" };
    }
    return { ancestors: [ADMIN_EXAMS, { href: "/admin/performance", label: "Student Tracking" }], current: "Student Examinations" };
  }

  const scheduleExamDetails = pathname.match(/^\/admin\/student-schedule\/(\d+)\/(\d+)$/);
  if (scheduleExamDetails) {
    const studentId = scheduleExamDetails[1];
    return {
      ancestors: [ADMIN_USERS, { href: "/admin/sections/students", label: "Students" }, { href: "/admin/schedules", label: "Student Schedule" }, { href: `/admin/student-examinations/${studentId}?scope=schedule`, label: "Student Examinations" }],
      current: "Examination Details",
    };
  }

  const studentReport = pathname.match(/^\/admin\/student-performance-report\/(\d+)\/(\d+)$/);
  if (studentReport) {
    const studentId = studentReport[2];
    const returnTo = routeQuery.returnTo.startsWith("/admin/") && !routeQuery.returnTo.startsWith("//")
      ? routeQuery.returnTo
      : `/admin/student-examinations/${studentId}?scope=global`;
    const fromSchedule = returnTo.includes("scope=schedule");
    const ancestors: Crumb[] = fromSchedule
      ? [ADMIN_USERS, { href: "/admin/sections/students", label: "Students" }, { href: "/admin/schedules", label: "Student Schedule" }, { href: returnTo, label: "Student Examinations" }]
      : [ADMIN_USERS, { href: "/admin/sections/students", label: "Students" }, { href: "/admin/student-performance", label: "Student Performance" }, { href: returnTo, label: "Student Examinations" }];
    return { ancestors, current: "Examination Report" };
  }

  if (pathname === "/admin/questions") return { ancestors: [ADMIN_BANKS], current: "Questions" };
  if (pathname === "/admin/exams") return { ancestors: [ADMIN_EXAMS], current: "Examinations" };

  const examQuestionBank = pathname.match(/^\/admin\/exams\/([^/]+)\/question-bank$/);
  if (examQuestionBank) return { ancestors: [ADMIN_EXAMS, { href: "/admin/exams", label: "Examinations" }], current: "Examination Bank" };
  const examDetails = pathname.match(/^\/admin\/exams\/([^/]+)$/);
  if (examDetails) return { ancestors: [ADMIN_EXAMS, { href: "/admin/exams", label: "Examinations" }], current: "Examination Details" };
  return null;
}

function staffBreadcrumbs(pathname: string, role: string): Breadcrumbs | null {
  // Section C (the all-examinations list and its detail pages) is Admin-only.
  if (role === "examiner" && (
    pathname === "/staff/examinations" ||
    /^\/staff\/examinations\/[^/]+$/.test(pathname)
  )) return null;

  const isAdmin = role === "admin";
  const examParent = isAdmin ? ADMIN_EXAMS : EXAMINER_EXAMS;
  const bankParent = isAdmin ? ADMIN_BANKS : EXAMINER_BANKS;

  if (pathname === "/staff/question-banks") {
    return { ancestors: bankParent ? [bankParent] : [], current: "All Question Banks" };
  }
  if (pathname === "/staff/manage-exams") {
    return { ancestors: examParent ? [examParent] : [], current: "Manage Examinations" };
  }
  if (pathname === "/staff/examinations") {
    return { ancestors: examParent ? [examParent] : [], current: "Examinations" };
  }
  if (pathname === "/staff/proctoring") {
    return {
      ancestors: [...(examParent ? [examParent] : []), { href: "/staff/manage-exams", label: "Manage Examinations" }],
      current: "Proctoring Review",
    };
  }
  if (/^\/staff\/question-banks\/[^/]+$/.test(pathname)) {
    return { ancestors: [...(bankParent ? [bankParent] : []), { href: "/staff/question-banks", label: "All Question Banks" }], current: "Question Bank Details" };
  }
  if (/^\/staff\/examinations\/[^/]+$/.test(pathname)) {
    return { ancestors: [...(examParent ? [examParent] : []), { href: "/staff/examinations", label: "Examinations" }], current: "Examination Details" };
  }
  if (/^\/staff\/manage-exams\/[^/]+\/evaluation\/[^/]+$/.test(pathname)) {
    return {
      ancestors: [...(examParent ? [examParent] : []), { href: "/staff/manage-exams", label: "Manage Examinations" }, { href: pathname.replace(/\/evaluation\/[^/]+$/, ""), label: "Examination Details" }],
      current: "Student Evaluation",
    };
  }
  if (/^\/staff\/manage-exams\/[^/]+$/.test(pathname)) {
    return { ancestors: [...(examParent ? [examParent] : []), { href: "/staff/manage-exams", label: "Manage Examinations" }], current: "Examination Details" };
  }
  return null;
}

function examinerBreadcrumbs(pathname: string, role: string): Breadcrumbs | null {
  const isAdmin = role === "admin";
  const bankParent = isAdmin ? ADMIN_BANKS : EXAMINER_BANKS;
  const examParent = isAdmin ? ADMIN_EXAMS : EXAMINER_EXAMS;
  const bankAncestors: Crumb[] = [
    bankParent,
    { href: "/examiner/question-banks", label: "Manage Question Banks" },
  ];
  const createExamAncestors: Crumb[] = [
    examParent,
    { href: "/examiner/exams", label: "Create Examination" },
  ];

  if (pathname === "/examiner/exams") {
    return { ancestors: [examParent], current: "Create Examination" };
  }
  if (pathname === "/examiner/question-banks") {
    return { ancestors: [bankParent], current: "Manage Question Banks" };
  }
  if (/^\/examiner\/question-banks\/[^/]+$/.test(pathname)) {
    return { ancestors: bankAncestors, current: "Question Bank Details" };
  }
  const examQuestionBank = pathname.match(/^\/examiner\/exams\/([^/]+)\/question-bank$/);
  if (examQuestionBank) {
    const ancestors = isAdmin
      ? [ADMIN_EXAMS, { href: "/staff/manage-exams", label: "Manage Examinations" }, { href: `/staff/manage-exams/${examQuestionBank[1]}`, label: "Examination Details" }]
      : [EXAMINER_EXAMS, { href: "/examiner/exams", label: "Create Examination" }];
    return { ancestors, current: "Examination Bank" };
  }
  if (/^\/examiner\/exams\/[^/]+\/select-question-bank$/.test(pathname)) {
    return { ancestors: createExamAncestors, current: "Select Question Bank" };
  }
  if (pathname === "/examiner/questions") {
    return { ancestors: bankAncestors, current: "Questions" };
  }
  if (pathname === "/examiner/grading") {
    return { ancestors: [examParent, { href: "/staff/manage-exams", label: "Manage Examinations" }], current: "Evaluation" };
  }
  if (pathname === "/examiner/results") {
    return { ancestors: [examParent, { href: "/staff/manage-exams", label: "Manage Examinations" }], current: "Results" };
  }
  return null;
}

function studentBreadcrumbs(pathname: string): Breadcrumbs | null {
  if (pathname === "/student/exams") return { ancestors: [], current: "Examinations" };
  if (/^\/student\/exam\/[^/]+$/.test(pathname)) return { ancestors: [{ href: "/student/exams", label: "Examinations" }], current: "Examination" };
  if (pathname === "/student/results") return { ancestors: [], current: "Results" };
  if (/^\/student\/results\/[^/]+$/.test(pathname)) return { ancestors: [{ href: "/student/results", label: "Results" }], current: "Result Details" };
  return null;
}

export default function SectionBreadcrumbNavigation() {
  const pathname = usePathname() || "";
  const [role, setRole] = useState("examiner");
  const [routeQuery, setRouteQuery] = useState({ scope: "tracking", returnTo: "" });
  const [loadingProgress, setLoadingProgress] = useState<GlobalProgress>(hiddenProgress);

  useEffect(() => {
    const originalFetch = window.fetch.bind(window);
    let pending = 0;
    let startedAt = 0;
    let label = "Loading your workspace";
    let visible = false;
    let hadFailure = false;
    let revealTimer: number | undefined;
    let progressTimer: number | undefined;
    let hideTimer: number | undefined;

    const clearTimers = () => {
      if (revealTimer !== undefined) window.clearTimeout(revealTimer);
      if (progressTimer !== undefined) window.clearInterval(progressTimer);
      if (hideTimer !== undefined) window.clearTimeout(hideTimer);
      revealTimer = undefined;
      progressTimer = undefined;
      hideTimer = undefined;
    };
    const updateEstimate = () => {
      const elapsed = Math.max(0, Date.now() - startedAt);
      // Estimated from elapsed time; exact server-side progress is not available for every request.
      const percent = Math.min(94, Math.round(7 + 87 * (1 - Math.exp(-elapsed / 12000))));
      setLoadingProgress({ visible: true, percent, label, complete: false, failed: hadFailure });
    };
    const finishRequest = (success: boolean) => {
      if (!success) hadFailure = true;
      pending = Math.max(0, pending - 1);
      if (pending > 0) return;
      if (revealTimer !== undefined) window.clearTimeout(revealTimer);
      if (progressTimer !== undefined) window.clearInterval(progressTimer);
      revealTimer = undefined;
      progressTimer = undefined;
      if (!visible) return;
      const failed = hadFailure;
      setLoadingProgress({
        visible: true,
        percent: failed ? 94 : 100,
        label: failed ? "A request could not be completed" : "Completed",
        complete: !failed,
        failed,
      });
      visible = false;
      hideTimer = window.setTimeout(() => setLoadingProgress(hiddenProgress), failed ? 1800 : 650);
    };

    window.fetch = ((...args: Parameters<typeof fetch>) => {
      const request = args[0];
      const url = typeof request === "string" ? request : request instanceof URL ? request.toString() : request.url;
      const requestMethod = String(
        args[1]?.method || (typeof Request !== "undefined" && request instanceof Request ? request.method : "GET")
      ).toUpperCase();
      // Ignore ordinary reads and authentication traffic. Opening/closing sections
      // and loading dashboards must not display a progress overlay.
      if (!["POST", "PUT", "PATCH", "DELETE"].includes(requestMethod)) return originalFetch(...args);
      if (/\/(auth\/(login|refresh|logout)|token\/refresh)(\/|\?|$)/i.test(url)) return originalFetch(...args);
      pending += 1;
      if (pending === 1) label = progressLabel(url, requestMethod);
      if (pending === 1) {
        if (hideTimer !== undefined) window.clearTimeout(hideTimer);
        hideTimer = undefined;
        startedAt = Date.now();
        hadFailure = false;
        visible = false;
        revealTimer = window.setTimeout(() => {
          if (pending > 0) {
            visible = true;
            setLoadingProgress({ visible: true, percent: 7, label, complete: false, failed: false });
            progressTimer = window.setInterval(updateEstimate, 150);
          }
        }, 250);
      } else if (visible) {
        setLoadingProgress((current) => ({ ...current, label }));
      }
      return originalFetch(...args).then(
        (response) => { finishRequest(response.ok); return response; },
        (error: unknown) => { finishRequest(false); throw error; },
      );
    }) as typeof window.fetch;

    return () => {
      clearTimers();
      window.fetch = originalFetch;
    };
  }, []);

  useEffect(() => {
    try {
      const storedUser = localStorage.getItem("examguard_user");
      const user = storedUser ? JSON.parse(storedUser) : null;
      if (user?.role) setRole(String(user.role));
    } catch {
      setRole("examiner");
    }
    const params = new URLSearchParams(window.location.search);
    setRouteQuery({
      scope: params.get("scope") || "tracking",
      returnTo: params.get("return_to") || "",
    });
  }, [pathname]);

  const showBreadcrumbs = !(
    pathname === "/account/management" ||
    pathname === "/account/security" ||
    pathname === "/admin/dashboard" ||
    pathname === "/examiner/dashboard" ||
    pathname === "/student/dashboard" ||
    !/^\/(admin|examiner|student|staff)(\/|$)/.test(pathname)
  );

  const examinerSharedSection = role === "examiner" &&
    /^\/admin\/sections\/(question-banks|examinations)$/.test(pathname);
  const dashboardHref = examinerSharedSection
    ? "/examiner/dashboard"
    : pathname.startsWith("/admin/") ||
      (role === "admin" && (pathname.startsWith("/examiner/") || pathname.startsWith("/staff/")))
      ? "/admin/dashboard"
      : pathname.startsWith("/student/")
        ? "/student/dashboard"
        : "/examiner/dashboard";

  const breadcrumbs =
    pathname.startsWith("/admin/")
      ? adminBreadcrumbs(pathname, routeQuery)
      : pathname.startsWith("/student/")
        ? studentBreadcrumbs(pathname)
        : pathname.startsWith("/staff/")
          ? staffBreadcrumbs(pathname, role)
          : examinerBreadcrumbs(pathname, role);

  const pathParts = pathname.split("/").filter(Boolean);
  const lastPart = pathParts[pathParts.length - 1];
  const current = breadcrumbs?.current || lastPart?.replace(/-/g, " ").replace(/\b\w/g, (letter) => letter.toUpperCase()) || "Details";
  const ancestors = breadcrumbs?.ancestors || [];

  return (
    <>
      {loadingProgress.visible && (
        <div role="status" aria-live="polite" style={{ position: "fixed", inset: "0 0 auto", zIndex: 10050, pointerEvents: "none" }}>
          <div aria-hidden="true" style={{ height: 3, width: "100%", overflow: "hidden", background: "rgba(148,170,190,.12)" }}>
            <span style={{ display: "block", height: "100%", width: (loadingProgress.complete ? 100 : loadingProgress.percent) + "%", background: "linear-gradient(90deg,#ff0000 0%,#ff7f00 16.66%,#ffff00 33.33%,#00a000 50%,#0000ff 66.66%,#4b0082 83.33%,#8b00ff 100%)", transition: "width .2s ease", boxShadow: "0 0 12px rgba(94,196,201,.4)" }} />
          </div>
          <div style={{ position: "fixed", top: 14, right: 14, width: "min(360px,calc(100vw - 28px))", padding: "13px 15px 11px", border: "1px solid rgba(94,196,201,.24)", borderRadius: 13, background: "rgba(13,27,42,.97)", color: "#e8eef5", boxShadow: "0 14px 38px rgba(0,0,0,.32)", backdropFilter: "blur(14px)", pointerEvents: "auto" }}>
            <div style={{ display: "flex", alignItems: "center", gap: 9, fontSize: 12 }}>
              <span aria-hidden="true" style={{ width: 8, height: 8, flex: "none", borderRadius: "50%", background: loadingProgress.failed ? "#e18a8a" : loadingProgress.complete ? "#6fd0a0" : "#70c4c5" }} />
              <span style={{ minWidth: 0, flex: 1, color: "#dbe7ef", fontWeight: 650 }}>{loadingProgress.label}</span>
              <strong style={{ color: "#9bd6d5", fontVariantNumeric: "tabular-nums", fontSize: 13 }}>{loadingProgress.complete ? "100%" : loadingProgress.percent + "%"}</strong>
            </div>
            <div role="progressbar" aria-label="Estimated loading progress" aria-valuemin={0} aria-valuemax={100} aria-valuenow={loadingProgress.complete ? 100 : loadingProgress.percent} style={{ height: 6, marginTop: 10, overflow: "hidden", borderRadius: 999, background: "rgba(148,170,190,.16)" }}>
              <span style={{ display: "block", height: "100%", width: (loadingProgress.complete ? 100 : loadingProgress.percent) + "%", borderRadius: 999, background: loadingProgress.failed ? "#c87575" : loadingProgress.complete ? "#4cae83" : "linear-gradient(90deg,#287d91,#78c7c4)", transition: "width .2s ease" }} />
            </div>
            <p style={{ margin: "8px 0 0", color: "#93a8b8", fontSize: 10, lineHeight: 1.45 }}>
              {loadingProgress.failed ? "Please check the message on this page and try again." : loadingProgress.complete ? "Your request has finished." : "Estimated progress. Actual completion depends on the server and connection."}
            </p>
          </div>
        </div>
      )}
      {showBreadcrumbs && (
        <nav aria-label="Previous sections" className="mx-auto mb-5 flex w-full max-w-7xl flex-wrap items-center gap-2 rounded-xl border border-white/10 bg-slate-900/80 px-4 py-3 text-sm">
          <Link href={dashboardHref} className="font-semibold text-blue-300 transition hover:text-blue-200">Dashboard</Link>
          {ancestors.map((item) => (
            <span key={item.href} className="flex items-center gap-2">
              <span aria-hidden="true" className="text-slate-500">/</span>
              <Link href={item.href} className="text-slate-300 transition hover:text-white">{item.label}</Link>
            </span>
          ))}
          <span aria-hidden="true" className="text-slate-500">/</span>
          <span aria-current="page" className="font-semibold text-white">{current}</span>
        </nav>
      )}
    </>
  );
}
