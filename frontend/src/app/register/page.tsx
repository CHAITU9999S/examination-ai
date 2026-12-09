import Link from "next/link";

export default function RegisterPage() {
  return (
    <main className="eg-login-shell flex min-h-screen items-center justify-center px-4 py-12 text-white">
      <section className="eg-login-panel w-full max-w-xl p-8 text-center sm:p-10">
        <Link href="/" className="text-3xl font-bold tracking-tight">
          ExamGuard <span className="text-blue-400">AI</span>
        </Link>
        <h1 className="mt-8 text-2xl font-bold">Account registration is managed by administrators</h1>
        <p className="mt-4 leading-7 text-slate-300">
          Public registration is not available. Please contact your institution's
          Administrator to create your Student, Examiner, or Admin account.
        </p>
        <Link href="/login" className="eg-primary-action mt-7 inline-flex">
          Go to sign in
        </Link>
      </section>
    </main>
  );
}
