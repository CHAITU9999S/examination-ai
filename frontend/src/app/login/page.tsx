
"use client";

import { FormEvent, useEffect, useRef, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";

interface BeforeInstallPromptEvent extends Event {
  prompt: () => Promise<void>;
  userChoice: Promise<{ outcome: "accepted" | "dismissed"; platform: string }>;
}

interface LoginResponse {
  access_token?: string;
  refresh_token?: string;
  token_type?: string;
  detail?: string | { code?: string; message?: string; device?: string; ip_address?: string | null; logged_in_at?: string | null; takeover_token?: string };
  user?: UserResponse;
}

interface ActiveSessionPrompt {
  message: string;
  device: string;
  ip_address?: string | null;
  logged_in_at?: string | null;
  takeover_token: string;
}

interface UserResponse {
  id: number;
  full_name: string;
  email: string;
  role: "student" | "examiner" | "admin";
  is_active: boolean;
}

const API_URL =
  process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

export default function LoginPage() {
  const router = useRouter();

  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);
  const submissionInProgress = useRef(false);
  const [sessionReplaced, setSessionReplaced] = useState(false);
  const [activeSessionPrompt, setActiveSessionPrompt] = useState<ActiveSessionPrompt | null>(null);
  const [terminationComplete, setTerminationComplete] = useState(false);
  const [terminating, setTerminating] = useState(false);
  const deferredInstallPrompt = useRef<BeforeInstallPromptEvent | null>(null);
  const [isAppInstalled, setIsAppInstalled] = useState(false);
  const [installPromptAvailable, setInstallPromptAvailable] = useState(false);
  const [showInstallHelp, setShowInstallHelp] = useState(false);
  const [installPlatform, setInstallPlatform] = useState<"ios" | "other">("other");

  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    setSessionReplaced(params.get("reason") === "session_replaced" || params.get("reason") === "session_terminated");

    // Wake a sleeping free-tier API while the student enters their credentials.
    // This keeps the cold-start delay out of the login button's critical path.
    void fetch(`${API_URL}/health`, { method: "GET", cache: "no-store", keepalive: true }).catch(() => undefined);
  }, []);

  useEffect(() => {
    const standalone = window.matchMedia("(display-mode: standalone)").matches
      || (navigator as Navigator & { standalone?: boolean }).standalone === true;
    setIsAppInstalled(standalone);

    const userAgent = window.navigator.userAgent.toLowerCase();
    const isIOS = /iphone|ipad|ipod/.test(userAgent)
      || (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
    setInstallPlatform(isIOS ? "ios" : "other");

    const handleBeforeInstallPrompt = (event: Event) => {
      event.preventDefault();
      deferredInstallPrompt.current = event as BeforeInstallPromptEvent;
      setInstallPromptAvailable(true);
    };
    const handleAppInstalled = () => {
      deferredInstallPrompt.current = null;
      setInstallPromptAvailable(false);
      setIsAppInstalled(true);
      setShowInstallHelp(false);
    };

    window.addEventListener("beforeinstallprompt", handleBeforeInstallPrompt);
    window.addEventListener("appinstalled", handleAppInstalled);
    return () => {
      window.removeEventListener("beforeinstallprompt", handleBeforeInstallPrompt);
      window.removeEventListener("appinstalled", handleAppInstalled);
    };
  }, []);

  async function handleInstallClick() {
    const installEvent = deferredInstallPrompt.current;
    if (!installEvent) {
      setShowInstallHelp((visible) => !visible);
      return;
    }

    await installEvent.prompt();
    const choice = await installEvent.userChoice;
    if (choice.outcome === "accepted") {
      setShowInstallHelp(false);
    }
    deferredInstallPrompt.current = null;
    setInstallPromptAvailable(false);
  }

  async function handleLogin(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();

    if (submissionInProgress.current) return;
    setError("");

    if (!email.trim() || !password) {
      setError("Please enter your email address and password.");
      return;
    }

    submissionInProgress.current = true;
    setLoading(true);

    try {
      const loginResponse = await fetch(`${API_URL}/auth/login`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
        },
        body: JSON.stringify({
          email: email.trim(),
          password,
        }),
      });

      const loginData: LoginResponse = await loginResponse
        .json()
        .catch(() => ({}));

      if (!loginResponse.ok) {
        if (loginResponse.status === 409 && typeof loginData.detail === "object" && loginData.detail?.code === "ACTIVE_SESSION_EXISTS" && loginData.detail.takeover_token) {
          setActiveSessionPrompt({
            message: loginData.detail.message || "This account is already signed in elsewhere.",
            device: loginData.detail.device || "Previously signed-in device",
            ip_address: loginData.detail.ip_address,
            logged_in_at: loginData.detail.logged_in_at,
            takeover_token: loginData.detail.takeover_token,
          });
          setError("");
          return;
        }
        throw new Error(typeof loginData.detail === "string" ? loginData.detail : loginData.detail?.message || "Invalid email address or password.");
      }

      if (!loginData.access_token) {
        throw new Error("The server did not return an access token.");
      }

      let user: UserResponse;

      if (loginData.user) {
        // Newer backends return the authenticated profile with the token,
        // avoiding a second sequential request after successful sign-in.
        user = loginData.user;
      } else {
        // Keep compatibility with an older backend during deployment rollout.
        const userResponse = await fetch(`${API_URL}/users/me`, {
          method: "GET",
          headers: {
            Authorization: `Bearer ${loginData.access_token}`,
            "Content-Type": "application/json",
          },
        });

        if (!userResponse.ok) {
          throw new Error(
            "Login succeeded, but your account information could not be loaded."
          );
        }

        user = await userResponse.json();
      }

      if (!user.is_active) {
        throw new Error("Your account is inactive. Contact an administrator.");
      }

      const dashboardRoutes: Record<UserResponse["role"], string> = {
        student: "/student/dashboard",
        examiner: "/examiner/dashboard",
        admin: "/admin/dashboard",
      };

      const destination = dashboardRoutes[user.role];

      if (!destination) {
        throw new Error("Your account has an unsupported role.");
      }

      localStorage.setItem("examguard_access_token", loginData.access_token);
      if (loginData.refresh_token) {
        localStorage.setItem("examguard_refresh_token", loginData.refresh_token);
      }
      localStorage.setItem("examguard_user", JSON.stringify(user));

      router.replace(destination);
    } catch (err) {
      setError(
        err instanceof Error
          ? err.message
          : "Unable to connect to the server. Please try again."
      );
    } finally {
      submissionInProgress.current = false;
      setLoading(false);
    }
  }

  async function terminateExistingSession() {
    if (!activeSessionPrompt?.takeover_token || terminating) return;
    setTerminating(true);
    setError("");
    try {
      const response = await fetch(`${API_URL}/auth/terminate-session`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ takeover_token: activeSessionPrompt.takeover_token }),
      });
      const data = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(typeof data.detail === "string" ? data.detail : "Unable to terminate the previous session. Please sign in again.");
      setActiveSessionPrompt(null);
      setTerminationComplete(true);
      setPassword("");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Unable to terminate the previous session.");
    } finally {
      setTerminating(false);
    }
  }

  return (
    <main className="eg-login-shell flex min-h-screen items-center justify-center px-4 py-10 text-white">
      <div className="grid w-full max-w-5xl gap-6 lg:grid-cols-[1fr_.88fr] lg:items-center">
        <div className="mb-8 text-center lg:text-left">
          <Link href="/" className="text-3xl font-bold tracking-tight">
            ExamGuard <span className="text-blue-400">AI</span>
          </Link>

          <h1 className="mt-8 text-3xl font-bold lg:text-4xl">
            Secure access to your workspace
          </h1>

          <p className="mt-2 text-slate-400">
            Authenticate to open the examination workspace assigned to your role.
          </p>
          <p className="mt-3 text-sm text-blue-300">
            For account security, you will be asked before ending an active session on another device.
          </p>
        </div>

        <form
          onSubmit={handleLogin}
          className="eg-login-panel p-7 sm:p-8"
        >
          {terminationComplete && (
            <div role="status" className="mb-5 rounded-lg border border-emerald-500/30 bg-emerald-500/10 px-4 py-3 text-sm text-emerald-200">
              The previous device session was terminated successfully. You can sign in now.
            </div>
          )}

          {activeSessionPrompt && (
            <div role="alert" className="mb-5 rounded-xl border border-amber-400/40 bg-amber-500/10 p-4 text-sm text-amber-100">
              <p className="font-semibold">{activeSessionPrompt.message}</p>
              <p className="mt-2 text-amber-100/80">Device: {activeSessionPrompt.device}</p>
              {activeSessionPrompt.ip_address && <p className="mt-1 text-amber-100/80">IP address: {activeSessionPrompt.ip_address}</p>}
              {activeSessionPrompt.logged_in_at && <p className="mt-1 text-amber-100/80">Signed in: {new Date(activeSessionPrompt.logged_in_at).toLocaleString()}</p>}
              <p className="mt-3 text-amber-100/80">If you continue, the previous device will be signed out. If you do nothing, that device remains signed in.</p>
              <button type="button" onClick={terminateExistingSession} disabled={terminating} className="mt-4 w-full rounded-lg bg-amber-300 px-4 py-3 font-semibold text-slate-950 transition hover:bg-amber-200 disabled:opacity-60">
                {terminating ? "Terminating previous session..." : "Terminate Existing Session"}
              </button>
              <button type="button" onClick={() => setActiveSessionPrompt(null)} className="mt-2 w-full rounded-lg border border-white/20 px-4 py-2 text-slate-100 hover:bg-white/5">Keep Previous Session</button>
            </div>
          )}

          {sessionReplaced && (
            <div
              role="status"
              className="mb-5 rounded-lg border border-amber-500/30 bg-amber-500/10 px-4 py-3 text-sm text-amber-200"
            >
              This account was signed in on another device, so this device was signed out. Sign in again to continue.
            </div>
          )}

          {error && (
            <div
              role="alert"
              className="mb-5 rounded-lg border border-red-500/30 bg-red-500/10 px-4 py-3 text-sm text-red-300"
            >
              {error}
            </div>
          )}

          <div className="mb-5">
            <label
              htmlFor="email"
              className="mb-2 block text-sm font-medium text-slate-200"
            >
              Email address
            </label>

            <input
              id="email"
              name="email"
              type="email"
              autoComplete="email"
              required
              value={email}
              onChange={(event) => setEmail(event.target.value)}
              placeholder="Enter your email address"
              className="w-full rounded-lg border border-slate-700 bg-slate-800 px-4 py-3 text-white outline-none transition placeholder:text-slate-500 focus:border-blue-500 focus:ring-2 focus:ring-blue-500/20"
            />
          </div>

          <div className="mb-6">
            <label
              htmlFor="password"
              className="mb-2 block text-sm font-medium text-slate-200"
            >
              Password
            </label>

            <div className="relative">
              <input
                id="password"
                name="password"
                type={showPassword ? "text" : "password"}
                autoComplete="current-password"
                required
                value={password}
                onChange={(event) => setPassword(event.target.value)}
                placeholder="Enter your password"
                className="w-full rounded-lg border border-slate-700 bg-slate-800 px-4 py-3 pr-12 text-white outline-none transition placeholder:text-slate-500 focus:border-blue-500 focus:ring-2 focus:ring-blue-500/20"
              />
              <button
                type="button"
                onClick={() => setShowPassword((visible) => !visible)}
                aria-label={showPassword ? "Hide password" : "Show password"}
                aria-pressed={showPassword}
                className="absolute inset-y-0 right-0 flex items-center px-4 text-slate-400 transition hover:text-white focus:outline-none focus:ring-2 focus:ring-inset focus:ring-blue-500"
              >
                {showPassword ? (
                  <svg
                    xmlns="http://www.w3.org/2000/svg"
                    width="20"
                    height="20"
                    viewBox="0 0 24 24"
                    fill="none"
                    stroke="currentColor"
                    strokeWidth="2"
                    strokeLinecap="round"
                    strokeLinejoin="round"
                    aria-hidden="true"
                  >
                    <path d="M3 3l18 18" />
                    <path d="M10.6 10.6a2 2 0 0 0 2.8 2.8" />
                    <path d="M9.9 5.2A10.8 10.8 0 0 1 12 5c5 0 8.5 4.5 9.5 7-.4 1-1.2 2.2-2.3 3.3" />
                    <path d="M6.2 6.2C3.9 7.7 2.8 10 2.5 12c1 2.5 4.5 7 9.5 7 1.3 0 2.5-.3 3.6-.8" />
                  </svg>
                ) : (
                  <svg
                    xmlns="http://www.w3.org/2000/svg"
                    width="20"
                    height="20"
                    viewBox="0 0 24 24"
                    fill="none"
                    stroke="currentColor"
                    strokeWidth="2"
                    strokeLinecap="round"
                    strokeLinejoin="round"
                    aria-hidden="true"
                  >
                    <path d="M2.5 12s3.5-7 9.5-7 9.5 7 9.5 7-3.5 7-9.5 7-9.5-7-9.5-7z" />
                    <circle cx="12" cy="12" r="3" />
                  </svg>
                )}
              </button>
            </div>
          </div>

          <button
            type="submit"
            disabled={loading}
            className="w-full rounded-lg bg-blue-600 px-4 py-3 font-semibold text-white transition hover:bg-blue-500 disabled:cursor-not-allowed disabled:opacity-60"
          >
            {loading ? "Signing in..." : "Sign In"}
          </button>

          <div className="mt-6 rounded-lg border border-white/10 bg-slate-900/60 px-4 py-3 text-left text-xs leading-5 text-slate-400">
            <p className="font-semibold text-slate-200">Need a new account?</p>
            <p className="mt-1">Students: contact an Examiner or Administrator. Examiners: contact an Administrator. Administrators: contact another Administrator or the Backend Operator.</p>
          </div>

          {!isAppInstalled && (
            <section className="mt-5 rounded-lg border border-blue-400/25 bg-blue-500/5 p-4" aria-label="Install ExamGuard AI">
              <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
                <div>
                  <p className="text-sm font-semibold text-slate-100">Use ExamGuard AI like an app</p>
                  <p className="mt-1 text-xs leading-5 text-slate-400">Add it to your home screen for quick, app-style access.</p>
                </div>
                <button
                  type="button"
                  onClick={handleInstallClick}
                  className="shrink-0 rounded-lg border border-blue-400/50 bg-blue-500/15 px-4 py-2.5 text-sm font-semibold text-blue-200 transition hover:bg-blue-500/25 focus:outline-none focus:ring-2 focus:ring-blue-400"
                >
                  {installPromptAvailable ? "Install ExamGuard AI" : "How to install"}
                </button>
              </div>
              {showInstallHelp && (
                <div className="mt-3 border-t border-white/10 pt-3 text-xs leading-5 text-slate-300" role="status">
                  {installPlatform === "ios" ? (
                    <p>On your iPhone or iPad, open this website in Safari, tap the Share button, then choose “Add to Home Screen” and confirm.</p>
                  ) : (
                    <p>In Chrome or Edge, open the browser menu (⋮ or …) and choose “Install app” or “Add to Home screen”. If an install icon appears in the address bar, you can use that instead.</p>
                  )}
                  <p className="mt-2 text-slate-400">Installation is optional. You can continue using the website in your browser.</p>
                </div>
              )}
            </section>
          )}
        </form>

        <p className="mt-6 text-center text-xs text-slate-500">
          Secure access for candidates, examiners, and administrators.
        </p>

        <div className="mt-6 text-center">
          <Link
            href="/"
            className="text-sm text-slate-400 transition hover:text-white"
          >
            ← Back to Home
          </Link>
        </div>
      <aside className="eg-login-aside hidden p-8 lg:block">
        <p className="eg-role-kicker">EXAMGUARD AI · SECURE ACCESS</p>
        <h2 className="mt-4 text-3xl font-extrabold leading-tight text-white">The examination environment starts here.</h2>
        <p className="mt-4 max-w-md text-sm leading-7 text-slate-300">A controlled workspace for candidates, examiners, and administrators. Sign in with your assigned account to continue to the tools and records for your role.</p>
        <div className="mt-8 space-y-3">
          {[
            ["01","Candidate assessment","Scheduled examinations and secure attempt access"],
            ["02","Examination operations","Question papers, evaluation, and candidate oversight"],
            ["03","Institutional control","Accounts, permissions, and platform security"],
          ].map(([number,title,description]) => (
            <div key={number} className="flex gap-4 rounded-xl border border-white/10 bg-slate-950/25 p-4">
              <span className="eg-role-mark h-9 w-9 text-xs">{number}</span>
              <div><p className="text-sm font-bold text-slate-100">{title}</p><p className="mt-1 text-xs leading-5 text-slate-400">{description}</p></div>
            </div>
          ))}
        </div>
        <p className="mt-8 text-xs text-slate-500">Authorized access only · Activity may be recorded for account security</p>
      </aside>
      </div>
    </main>
  );
}
