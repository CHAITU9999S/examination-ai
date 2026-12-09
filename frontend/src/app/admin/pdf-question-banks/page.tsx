"use client";

import Link from "next/link";
import AdminSectionNavigation from "../components/AdminSectionNavigation";

export default function AdminPDFQuestionBanksPage() {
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
          <AdminSectionNavigation
            previousHref="/admin/sections/question-banks"
            previousLabel="Question Bank"
          />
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
