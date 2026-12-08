"use client";

import { useEffect } from "react";
import { useRouter } from "next/navigation";

// Import-time installation ensures the interceptor is ready before page
// effects issue requests, including older pages that still call fetch().
import { installAccountTokenRefreshInterceptor } from "@/services/api";

installAccountTokenRefreshInterceptor();

export default function AccountTokenRefresh() {
  const router = useRouter();

  useEffect(() => {
    const apiUrl = (process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000").replace(/\\/+$/, "");
    let checking = false;
    const checkSession = async () => {
      if (checking) return;
      const accessToken = localStorage.getItem("examguard_access_token");
      if (!accessToken) return;
      checking = true;
      try {
        const profile = await fetch(`${apiUrl}/users/me`, {
          headers: { Authorization: `Bearer ${accessToken}` },
          cache: "no-store",
        });
        if (profile.ok) return;
        if (profile.status !== 401) return;

        // An expired access token may still be renewed. A terminated device's
        // refresh token is revoked by the server, so this renewal will fail.
        const refreshToken = localStorage.getItem("examguard_refresh_token");
        if (refreshToken) {
          const refresh = await fetch(`${apiUrl}/auth/refresh`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ refresh_token: refreshToken }),
            cache: "no-store",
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
        router.replace("/login?reason=session_terminated");
      } catch {
        // A temporary network failure must not sign the user out.
      } finally {
        checking = false;
      }
    };

    const interval = window.setInterval(checkSession, 6000);
    void checkSession();
    return () => window.clearInterval(interval);
  }, [router]);

  return null;
}
