import Link from "next/link";

const features = [
  { icon: "▣", title: "Secure online examinations", description: "Students can access assigned examinations and complete them within the configured schedule and time limits." },
  { icon: "✦", title: "AI-assisted proctoring", description: "Examination monitoring helps authorized staff review relevant activity and submitted proctoring evidence." },
  { icon: "☷", title: "Question management", description: "Examiners can organize question banks, prepare papers, and configure examination settings." },
  { icon: "▥", title: "Evaluation and insights", description: "Review submissions, evaluate answers, and publish performance reports for students." },
];

export default function HomePage() {
  return (
    <main className="eg-home">
      <header className="eg-home-header sticky top-0 z-30">
        <div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-4 px-5 py-4 sm:px-8">
          <Link href="/" className="flex items-center gap-3">
            <span className="flex h-10 w-10 items-center justify-center rounded-xl bg-blue-600 text-lg font-black text-white shadow-lg shadow-blue-950/40">E</span>
            <span className="text-xl font-extrabold tracking-tight text-white">ExamGuard <span className="text-blue-400">AI</span><span className="mt-0.5 block text-[10px] font-semibold uppercase tracking-[.2em] text-slate-500">Examination platform</span></span>
          </Link>
          <nav className="flex items-center gap-3">
            <Link href="/login" className="rounded-xl px-4 py-2.5 text-sm font-semibold text-slate-200 transition hover:bg-white/5 hover:text-white">Sign in</Link>
            <Link href="/register" className="eg-primary-action text-sm">Candidate registration <span aria-hidden="true">→</span></Link>
          </nav>
        </div>
      </header>

      <div className="mx-auto max-w-7xl px-5 py-10 sm:px-8 sm:py-14">
        <section className="eg-home-hero grid items-center gap-10 px-6 py-10 sm:px-10 sm:py-14 lg:grid-cols-[1.25fr_.75fr] lg:px-14">
          <div className="relative z-10">
            <p className="eg-eyebrow">Professional online assessment operations</p>
            <h1 className="mt-4 max-w-3xl text-4xl font-extrabold leading-[1.12] tracking-tight text-white sm:text-5xl lg:text-6xl">A secure environment for <span className="text-blue-400">high-stakes examinations.</span></h1>
            <p className="mt-6 max-w-2xl text-base leading-8 text-slate-300 sm:text-lg">Conduct scheduled examinations, manage assessment operations, monitor candidate activity, and review reliable performance records from one controlled platform.</p>
            <div className="mt-8 flex flex-wrap gap-3">
              <Link href="/login" className="eg-primary-action px-6 py-3">Sign in to your workspace <span aria-hidden="true">→</span></Link>
              <Link href="/register" className="eg-secondary-action px-6 py-3">Candidate registration</Link>
            </div>
            <div className="mt-9 flex flex-wrap gap-x-7 gap-y-3 text-xs font-semibold text-slate-400">
              <span>✓ Role-based workspaces</span><span>✓ Timed assessments</span><span>✓ Performance reporting</span>
            </div>
          </div>
          <div className="relative mx-auto w-full max-w-sm">
            <div className="absolute -inset-5 rounded-full bg-blue-500/10 blur-3xl" />
            <div className="relative rounded-2xl border border-blue-300/15 bg-slate-950/65 p-5 shadow-2xl shadow-black/30">
              <div className="flex items-center justify-between border-b border-white/10 pb-4">
                <div><p className="text-sm font-bold text-white">Examination operations</p><p className="mt-1 text-xs text-slate-500">Secure assessment operations</p></div>
                <span className="rounded-full border border-emerald-400/20 bg-emerald-400/10 px-3 py-1 text-[10px] font-bold uppercase tracking-wider text-emerald-300">Ready</span>
              </div>
              <div className="mt-5 space-y-3">
                {[["01","Prepare","Build question banks and examination papers"],["02","Conduct","Run secure, timed online assessments"],["03","Review","Evaluate submissions and performance"]].map(([number,title,description]) => (
                  <div key={number} className="flex gap-4 rounded-xl border border-white/5 bg-white/[.035] p-4">
                    <span className="flex h-9 w-9 flex-none items-center justify-center rounded-lg bg-blue-500/15 text-xs font-bold text-blue-300">{number}</span>
                    <div><p className="text-sm font-bold text-slate-100">{title}</p><p className="mt-1 text-xs leading-5 text-slate-400">{description}</p></div>
                  </div>
                ))}
              </div>
              <p className="mt-5 text-center text-[11px] text-slate-500">Controlled access · Role-based operations</p>
            </div>
          </div>
        </section>

        <section className="mt-14 sm:mt-16">
          <div className="mb-6 flex flex-wrap items-end justify-between gap-3"><div><p className="eg-eyebrow">Platform capabilities</p><h2 className="mt-2 text-2xl font-extrabold text-white sm:text-3xl">A complete examination operations platform</h2></div><p className="max-w-md text-sm leading-6 text-slate-400">Dedicated workspaces for institutional administrators, examination staff, and candidates.</p></div>
          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
            {features.map((feature) => <article key={feature.title} className="eg-feature-card"><span className="eg-feature-icon" aria-hidden="true">{feature.icon}</span><h3 className="mt-5 text-base font-bold text-white">{feature.title}</h3><p className="mt-2 text-sm leading-6 text-slate-400">{feature.description}</p></article>)}
          </div>
        </section>

        <section className="mt-14 grid gap-5 lg:grid-cols-2">
          <article className="eg-panel p-6 sm:p-8"><p className="eg-eyebrow">For every role</p><h2 className="mt-2 text-xl font-bold text-white">Distinct workspaces for every responsibility</h2><div className="mt-5 space-y-4 text-sm"><div className="flex gap-3"><span className="text-blue-300">01</span><div><p className="font-bold text-slate-100">Administrators</p><p className="mt-1 text-slate-400">Manage accounts, examinations, access, and platform activity.</p></div></div><div className="flex gap-3"><span className="text-blue-300">02</span><div><p className="font-bold text-slate-100">Examiners</p><p className="mt-1 text-slate-400">Create examinations, manage questions, evaluate submissions, and review results.</p></div></div><div className="flex gap-3"><span className="text-blue-300">03</span><div><p className="font-bold text-slate-100">Candidates</p><p className="mt-1 text-slate-400">Attend assigned examinations and view published results.</p></div></div></div></article>
          <article className="eg-panel p-6 sm:p-8"><p className="eg-eyebrow">Account access</p><h2 className="mt-2 text-xl font-bold text-white">Secure access for your account</h2><p className="mt-3 text-sm leading-7 text-slate-400">Students can register using the student registration page. Administrator accounts are created through the protected setup process or by an existing administrator. Administrators can create examiner accounts from their workspace.</p><div className="mt-6 flex flex-wrap gap-3"><Link href="/login" className="eg-primary-action">Go to sign in</Link><Link href="/register" className="eg-secondary-action">Student registration</Link></div></article>
        </section>
        <footer className="mt-14 border-t border-white/10 py-7 text-center text-xs text-slate-500">© ExamGuard AI · Online Examination Management System</footer>
      </div>
    </main>
  );
}
