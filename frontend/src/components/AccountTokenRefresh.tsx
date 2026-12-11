"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";

export default function AccountTokenRefresh() {
  const router = useRouter();
  const [sessionMessage, setSessionMessage] = useState("");

  useEffect(() => {
    const apiUrl = (process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000").replace(/\/+$/, "");
    let checking = false;
    let terminated = false;
    let redirectTimer: number | undefined;
    const checkSession = async () => {
      if (checking || terminated) return;
      const accessToken = localStorage.getItem("examguard_access_token");
      if (!accessToken) return;
      checking = true;
      try {
        const profile = await fetch(apiUrl + "/users/me", { headers: { Authorization: "Bearer " + accessToken }, cache: "no-store" });
        if (profile.ok || profile.status !== 401) return;
        const profileData = await profile.json().catch(() => ({}));
        const terminatedElsewhere = /another device|no longer active|another session/i.test(String(profileData.detail || ""));
        const refreshToken = localStorage.getItem("examguard_refresh_token");
        if (refreshToken) {
          const refresh = await fetch(apiUrl + "/auth/refresh", {
            method: "POST", headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ refresh_token: refreshToken }), cache: "no-store",
          });
          if (refresh.ok) {
            const tokens = await refresh.json();
            if (tokens.access_token) localStorage.setItem("examguard_access_token", tokens.access_token);
            if (tokens.refresh_token) localStorage.setItem("examguard_refresh_token", tokens.refresh_token);
            return;
          }
        }
        localStorage.removeItem("examguard_access_token");
        localStorage.removeItem("examguard_refresh_token");
        localStorage.removeItem("examguard_user");
        for (let index = sessionStorage.length - 1; index >= 0; index -= 1) {
          const key = sessionStorage.key(index);
          if (key && key.startsWith("examguard_exam_")) sessionStorage.removeItem(key);
        }
        if (terminatedElsewhere) {
          terminated = true;
          setSessionMessage("You are being logged out here because you logged in somewhere else and that session was terminated.");
          redirectTimer = window.setTimeout(() => router.replace("/login?reason=session_terminated"), 3500);
        } else {
          router.replace("/login");
        }
      } catch {
        // A temporary network failure must not sign the user out.
      } finally { checking = false; }
    };
    const interval = window.setInterval(checkSession, 3000);
    void checkSession();
    return () => { window.clearInterval(interval); if (redirectTimer) window.clearTimeout(redirectTimer); };
  }, [router]);

  if (!sessionMessage) return null;
  return (
    <div role="alertdialog" aria-modal="true" aria-labelledby="session-terminated-title" className="fixed inset-0 z-[100] flex items-center justify-center bg-slate-950/85 p-5">
      <section className="w-full max-w-md rounded-2xl border border-amber-400/30 bg-slate-900 p-6 shadow-2xl">
        <h2 id="session-terminated-title" className="text-lg font-bold text-amber-200">Session ended</h2>
        <p className="mt-3 text-sm leading-6 text-slate-200">{sessionMessage}</p>
        <p className="mt-4 text-xs text-slate-400">You will be redirected to the login page.</p>
      </section>
    </div>
  );
}