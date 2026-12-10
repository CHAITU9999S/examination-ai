"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import AdminSectionNavigation from "../components/AdminSectionNavigation";

const API_URL = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

export default function AdminPDFQuestionBanksPage() {
  const router = useRouter();
  const [authorized, setAuthorized] = useState(false);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    async function verifyAdmin() {
      const token = localStorage.getItem("examguard_access_token");
      if (!token) {
        router.replace("/login");
        return;
      }
      try {
        const response = await fetch(API_URL + "/users/me", {
          headers: { Authorization: "Bearer " + token },
          cache: "no-store",
        });
        if (!response.ok) {
          router.replace("/login");
          return;
        }
        const user = await response.json();
        if (user.role !== "admin") {
          router.replace(user.role === "examiner" ? "/examiner/dashboard" : "/login");
          return;
        }
        setAuthorized(true);
      } catch {
        router.replace("/login");
      } finally {
        setLoading(false);
      }
    }
    void verifyAdmin();
  }, [router]);

  if (loading) {
    return <main className="flex min-h-screen items-center justify-center bg-slate-950 text-white">Verifying administrator access...</main>;
  }
  if (!authorized) return null;

  return (
    <main className="min-h-screen bg-slate-950 text-white">
      <header className="border-b border-white/10 bg-slate-900">
        <div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-4 px-6 py-5">
          <div>
            <Link href="/admin/dashboard" className="text-2xl font-bold">
              ExamGuard <span className="text-blue-400">AI</span>
            </Link>
            <p className="mt-1 text-sm text-slate-400">Administrator / PDF Question Banks</p>
          </div>
          <AdminSectionNavigation previousHref="/admin/sections/question-banks" previousLabel="Question Bank" />
        </div>
      </header>

      <div className="mx-auto max-w-7xl px-6 py-10">
        <section className="rounded-2xl border border-white/10 bg-slate-900 p-7">
          <p className="text-sm font-semibold uppercase tracking-wide text-cyan-300">Question Bank</p>
          <h1 className="mt-2 text-3xl font-bold">PDF Question Banks</h1>
          <p className="mt-3 max-w-3xl leading-7 text-slate-400">
            This section is reserved for PDF-based question banks. The PDF upload,
            processing, and management workflow will be added in the next stage
            of the requirements.
          </p>
        </section>
      </div>
    </main>
  );
}
