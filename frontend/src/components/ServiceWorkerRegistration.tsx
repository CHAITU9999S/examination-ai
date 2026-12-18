"use client";

import { useEffect } from "react";

export default function ServiceWorkerRegistration() {
  useEffect(() => {
    if (process.env.NODE_ENV !== "production" || !("serviceWorker" in navigator)) {
      return;
    }

    let cancelled = false;
    navigator.serviceWorker
      .register("/sw.js", { scope: "/", updateViaCache: "none" })
      .then((registration) => {
        if (!cancelled) {
          // Check for a newer worker without forcing activation or reloading open tabs.
          void registration.update().catch(() => undefined);
        }
      })
      .catch(() => {
        // PWA support is progressive enhancement; the website remains usable if registration fails.
      });

    return () => {
      cancelled = true;
    };
  }, []);

  return null;
}
