import Link from "next/link";

const features = [
  { icon: "▣", title: "Online examinations", description: "Students attend assigned exams with scheduled availability, timed sessions, and answer submission." },
  { icon: "✦", title: "AI-assisted question generation", description: "Examiners can use uploaded PDFs to generate questions based on the exam configuration." },
  { icon: "☷", title: "Question banks", description: "Create and manage question banks, then select questions when preparing examinations." },
  { icon: "◉", title: "Proctoring and flagged sessions", description: "Review examination activity and flagged sessions, with supporting proctoring information." },
  { icon: "▥", title: "Evaluation and reports", description: "Evaluate submissions, publish results, and review student performance." },
  { icon: "♙", title: "User and student management", description: "Authorized staff can manage accounts, access status, activity, and retained student data." },
];

export default function HomePage() {
  return (
    <main className="eg-home">
      <header className="eg-home-header sticky top-0 z-30">
        <div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-4 px-5 py-4 sm:px-8">
          <Link href="/" className="flex items-center gap-3">
            <span className="flex h-10 w-10 items-center justify-center rounded-xl bg-blue-600 text-lg font-black text-white shadow-lg shadow-blue-950/40">E</span>
            <span className="text-xl font-extrabold tracking-tight text-white">ExamGuard <span className="text-blue-400">AI</span><span className="mt-0.5 block text-[10px] font-semibold uppercase tracking-[.2em] text-slate-500">Online examination platform</span></span>
          </Link>
          <nav className="flex items-center gap-3">
            <Link href="/login" className="rounded-xl px-4 py-2.5 text-sm font-semibold text-slate-200 transition hover:bg-white/5 hover:text-white">Sign in</Link>
          </nav>
        </div>
      </header>

      <div className="mx-auto max-w-7xl px-5 py-10 sm:px-8 sm:py-14">
        <section className="eg-home-hero grid items-center gap-10 px-6 py-10 sm:px-10 sm:py-14 lg:grid-cols-[1.25fr_.75fr] lg:px-14">
          <div className="relative z-10">
            <p className="eg-eyebrow">Examination management, in one place</p>
            <h1 className="mt-4 max-w-3xl text-4xl font-extrabold leading-[1.12] tracking-tight text-white sm:text-5xl lg:text-6xl">Plan, conduct, and review examinations with <span className="text-blue-400">ExamGuard AI.</span></h1>
            <p className="mt-6 max-w-2xl text-base leading-8 text-slate-300 sm:text-lg">A role-based platform for managing users, preparing examinations, conducting timed assessments, reviewing proctoring activity, and tracking results.</p>
            <div className="mt-8 flex flex-wrap gap-3">
              <Link href="/login" className="eg-primary-action px-6 py-3">Sign in to your workspace <span aria-hidden="true">→</span></Link>
            </div>
            <div className="mt-9 flex flex-wrap gap-x-7 gap-y-3 text-xs font-semibold text-slate-400">
              <span>✓ Admin, Examiner and Student roles</span><span>✓ PDF-assisted question creation</span><span>✓ Examination reports</span>
            </div>
          </div>
          <div className="relative mx-auto w-full max-w-sm">
            <div className="absolute -inset-5 rounded-full bg-blue-500/10 blur-3xl" />
            <div className="relative rounded-2xl border border-blue-300/15 bg-slate-950/65 p-5 shadow-2xl shadow-black/30">
              <div className="flex items-center justify-between border-b border-white/10 pb-4">
                <div><p className="text-sm font-bold text-white">Examination workflow</p><p className="mt-1 text-xs text-slate-500">From preparation to reporting</p></div>
                <span className="rounded-full border border-blue-400/20 bg-blue-400/10 px-3 py-1 text-[10px] font-bold uppercase tracking-wider text-blue-300">ExamGuard AI</span>
              </div>
              <div className="mt-5 space-y-3">
                {[
                  ["01", "Prepare", "Build question banks and configure examinations"],
                  ["02", "Conduct", "Students attend assigned, timed examinations"],
                  ["03", "Review", "Check flagged activity, evaluate answers, and view reports"],
                ].map(([number, title, description]) => (
                  <div key={number} className="flex gap-4 rounded-xl border border-white/5 bg-white/[.035] p-4">
                    <span className="flex h-9 w-9 flex-none items-center justify-center rounded-lg bg-blue-500/15 text-xs font-bold text-blue-300">{number}</span>
                    <div><p className="text-sm font-bold text-slate-100">{title}</p><p className="mt-1 text-xs leading-5 text-slate-400">{description}</p></div>
                  </div>
                ))}
              </div>
              <p className="mt-5 text-center text-[11px] text-slate-500">Role-based access · Centralized examination records</p>
            </div>
          </div>
        </section>

        <section className="mt-14 sm:mt-16">
          <div className="mb-6 flex flex-wrap items-end justify-between gap-3"><div><p className="eg-eyebrow">Available capabilities</p><h2 className="mt-2 text-2xl font-extrabold text-white sm:text-3xl">What you can do with ExamGuard AI</h2></div><p className="max-w-md text-sm leading-6 text-slate-400">Tools for examination administrators, examiners, and students.</p></div>
          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
            {features.map((feature) => <article key={feature.title} className="eg-feature-card"><span className="eg-feature-icon" aria-hidden="true">{feature.icon}</span><h3 className="mt-5 text-base font-bold text-white">{feature.title}</h3><p className="mt-2 text-sm leading-6 text-slate-400">{feature.description}</p></article>)}
          </div>
        </section>

        <section className="mt-14 grid gap-5 lg:grid-cols-2">
          <article className="eg-panel p-6 sm:p-8"><p className="eg-eyebrow">Role-based workspaces</p><h2 className="mt-2 text-xl font-bold text-white">The right workspace for each role</h2><div className="mt-5 space-y-4 text-sm"><div className="flex gap-3"><span className="text-blue-300">01</span><div><p className="font-bold text-slate-100">Administrators</p><p className="mt-1 text-slate-400">Manage user accounts, view platform-wide examination information, and review activity and flagged sessions.</p></div></div><div className="flex gap-3"><span className="text-blue-300">02</span><div><p className="font-bold text-slate-100">Examiners</p><p className="mt-1 text-slate-400">Create and manage examinations, prepare questions, manage students, evaluate submissions, and review reports.</p></div></div><div className="flex gap-3"><span className="text-blue-300">03</span><div><p className="font-bold text-slate-100">Students</p><p className="mt-1 text-slate-400">Attend assigned examinations and view results when they are published.</p></div></div></div></article>
          <article className="eg-panel p-6 sm:p-8"><p className="eg-eyebrow">Getting started</p><h2 className="mt-2 text-xl font-bold text-white">Sign in to continue</h2><p className="mt-3 text-sm leading-7 text-slate-400">ExamGuard AI accounts are provided by authorized staff. If you need an account or help accessing your workspace, contact your institution's Administrator.</p><div className="mt-6 flex flex-wrap gap-3"><Link href="/login" className="eg-primary-action">Go to sign in</Link></div></article>
        </section>
        <footer className="mt-14 border-t border-white/10 py-7 text-center text-xs text-slate-500">© ExamGuard AI · Online Examination Management System</footer>
      </div>
    </main>
  );
}
