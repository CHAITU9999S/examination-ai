"use client";

// Import-time installation ensures the interceptor is ready before page
// effects issue requests, including older pages that still call fetch().
import { installAccountTokenRefreshInterceptor } from "@/services/api";

installAccountTokenRefreshInterceptor();

export default function AccountTokenRefresh() {
  return null;
}
