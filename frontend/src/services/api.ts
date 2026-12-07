
const API_BASE_URL = (
  process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000"
).replace(/\/+$/, "");

const TOKEN_KEY = "examguard_access_token";
const REFRESH_TOKEN_KEY = "examguard_refresh_token";
let refreshInFlight: Promise<string | null> | null = null;

async function refreshAccountToken(): Promise<string | null> {
  if (typeof window === "undefined") return null;
  if (refreshInFlight) return refreshInFlight;
  const refreshToken = localStorage.getItem(REFRESH_TOKEN_KEY);
  if (!refreshToken) return null;
  refreshInFlight = (async () => {
    try {
      const response = await fetch(`${API_BASE_URL}/auth/refresh`, {
        method: "POST", headers: { "Content-Type": "application/json", Accept: "application/json" },
        body: JSON.stringify({ refresh_token: refreshToken }), cache: "no-store",
      });
      if (!response.ok) {
        if (response.status === 401 || response.status === 403) {
          // Another browser tab may already have rotated this one-time token.
          const latestRefreshToken = localStorage.getItem(REFRESH_TOKEN_KEY);
          if (latestRefreshToken && latestRefreshToken !== refreshToken) {
            return localStorage.getItem(TOKEN_KEY);
          }
          if (latestRefreshToken === refreshToken) {
            localStorage.removeItem(TOKEN_KEY);
            localStorage.removeItem(REFRESH_TOKEN_KEY);
            localStorage.removeItem("examguard_user");
            window.location.replace("/login?reason=session_expired");
          }
        }
        return null;
      }
      const data = await response.json();
      if (typeof data?.access_token !== "string" || typeof data?.refresh_token !== "string") return null;
      // Do not restore credentials if the user logged out or signed in elsewhere.
      if (localStorage.getItem(REFRESH_TOKEN_KEY) !== refreshToken) {
        return localStorage.getItem(TOKEN_KEY);
      }
      localStorage.setItem(TOKEN_KEY, data.access_token);
      localStorage.setItem(REFRESH_TOKEN_KEY, data.refresh_token);
      if (data.user) localStorage.setItem("examguard_user", JSON.stringify(data.user));
      return data.access_token as string;
    } catch { return null; }
    finally { refreshInFlight = null; }
  })();
  return refreshInFlight;
}


// Legacy screens still use fetch() directly. Intercept protected backend calls
// so they receive the same automatic renewal behavior as requests through api.
// Examination tokens are excluded; their dedicated refresh endpoint remains
// responsible for their lifetime.
let accountFetchInterceptorInstalled = false;

function isAccountAccessToken(token: string | null): boolean {
  if (!token || typeof window === "undefined") return false;
  try {
    const encodedPayload = token.split(".")[1];
    if (!encodedPayload) return false;
    const base64 = encodedPayload.replace(/-/g, "+").replace(/_/g, "/");
    const padded = base64.padEnd(Math.ceil(base64.length / 4) * 4, "=");
    const payload = JSON.parse(window.atob(padded)) as { token_type?: string };
    return payload.token_type === "access";
  } catch {
    return false;
  }
}

export function installAccountTokenRefreshInterceptor(): void {
  if (typeof window === "undefined" || accountFetchInterceptorInstalled) return;

  const originalFetch = window.fetch.bind(window);
  const backendOrigin = new URL(API_BASE_URL, window.location.origin).origin;
  const fetchWithNetworkRetry = async (input: RequestInfo | URL, init?: RequestInit): Promise<Response> => {
    const requestUrl = new URL(
      input instanceof Request ? input.url : input.toString(),
      window.location.href
    );
    const method = (init?.method || (input instanceof Request ? input.method : "GET")).toUpperCase();

    // Retry safe reads and idempotent exam writes only. Never automatically
    // replay token rotation, pause/resume, exam start, or other one-time actions.
    const idempotentExamWrite =
      (method === "PUT" || method === "DELETE") ||
      (method === "POST" && /^\\/answers\\/\\d+(?:\\/upload)?$/.test(requestUrl.pathname));
    const canRetry =
      method === "GET" || method === "HEAD" || method === "OPTIONS" || idempotentExamWrite;
    const retryDelays = [800, 1600, 3200, 5000, 7000];

    for (let attempt = 0; ; attempt += 1) {
      try {
        const response = await originalFetch(
          input instanceof Request ? input.clone() : input,
          init
        );

        if (
          canRetry &&
          [502, 503, 504].includes(response.status) &&
          attempt < retryDelays.length
        ) {
          try { await response.body?.cancel(); } catch { /* response already closed */ }
          await new Promise((resolve) => window.setTimeout(resolve, retryDelays[attempt]));
          continue;
        }

        return response;
      } catch (error) {
        const requestWasAborted =
          Boolean(init?.signal?.aborted) ||
          (input instanceof Request && input.signal.aborted) ||
          (error instanceof DOMException && error.name === "AbortError");
        if (!canRetry || requestWasAborted || attempt >= retryDelays.length) throw error;

        // Render's free instance can briefly restart or wake from idle.
        // Bounded backoff lets the same safe request recover without a manual reload.
        await new Promise((resolve) => window.setTimeout(resolve, retryDelays[attempt]));
      }
    }
  };

  window.fetch = async (input: RequestInfo | URL, init?: RequestInit): Promise<Response> => {
    let requestUrl: URL;
    try {
      requestUrl = new URL(
        input instanceof Request ? input.url : input.toString(),
        window.location.href
      );
    } catch {
      return originalFetch(input, init);
    }

    // Leave non-backend requests and all authentication endpoints untouched.
    if (requestUrl.origin !== backendOrigin || requestUrl.pathname.startsWith("/auth/")) {
      return originalFetch(input, init);
    }

    const requestHeaders = new Headers(input instanceof Request ? input.headers : undefined);
    new Headers(init?.headers).forEach((value, key) => requestHeaders.set(key, value));
    const authorization = requestHeaders.get("Authorization") || "";
    const accountToken = authorization.match(/^Bearer\s+(.+)$/i)?.[1] || null;

    // Never substitute an account token for an examination-session token.
    // Safe reads still receive bounded retries when the backend briefly disconnects.
    if (!isAccountAccessToken(accountToken)) return fetchWithNetworkRetry(input, init);

    // Clone Request input before sending so a token-refresh retry can safely reuse its body.
    const retryRequest = input instanceof Request ? input.clone() : null;
    const response = await fetchWithNetworkRetry(input, init);
    if (response.status !== 401) return response;

    const renewedToken = await refreshAccountToken();
    if (!renewedToken) return response;

    const retryHeaders = new Headers(requestHeaders);
    retryHeaders.set("Authorization", `Bearer ${renewedToken}`);

    if (retryRequest) {
      return fetchWithNetworkRetry(new Request(retryRequest, { ...init, headers: retryHeaders }));
    }
    return fetchWithNetworkRetry(input, { ...init, headers: retryHeaders });
  };

  accountFetchInterceptorInstalled = true;
}

export class ApiError extends Error {
  status: number;
  detail: unknown;

  constructor(message: string, status: number, detail?: unknown) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.detail = detail;
  }
}

interface RequestOptions extends Omit<RequestInit, "body"> {
  body?: unknown;
  token?: string | null;
  auth?: boolean;
}

async function getErrorDetails(response: Response): Promise<unknown> {
  const contentType = response.headers.get("content-type") || "";

  if (contentType.includes("application/json")) {
    try {
      return await response.json();
    } catch {
      return null;
    }
  }

  try {
    return await response.text();
  } catch {
    return null;
  }
}

function getErrorMessage(detail: unknown, status: number): string {
  if (
    detail &&
    typeof detail === "object" &&
    "detail" in detail
  ) {
    const value = (detail as { detail: unknown }).detail;

    if (typeof value === "string") {
      return value;
    }

    if (Array.isArray(value)) {
      return value
        .map((item) =>
          item && typeof item === "object" && "msg" in item
            ? String(item.msg)
            : String(item)
        )
        .join(", ");
    }
  }

  if (typeof detail === "string" && detail.trim()) {
    return detail;
  }

  return `API request failed with status ${status}.`;
}

function getStoredToken(): string | null {
  if (typeof window === "undefined") {
    return null;
  }

  return localStorage.getItem(TOKEN_KEY);
}

async function request<T>(
  endpoint: string,
  options: RequestOptions = {}
): Promise<T> {
  const {
    body,
    token,
    auth = true,
    headers: customHeaders,
    ...fetchOptions
  } = options;

  const headers = new Headers(customHeaders);

  headers.set("Accept", "application/json");

  if (auth) {
    const accessToken = token ?? getStoredToken();

    if (accessToken) {
      headers.set("Authorization", `Bearer ${accessToken}`);
    }
  }

  let requestBody: BodyInit | undefined;

  if (body instanceof FormData) {
    // Let the browser set the multipart boundary automatically.
    requestBody = body;
  } else if (body !== undefined && body !== null) {
    headers.set("Content-Type", "application/json");
    requestBody = JSON.stringify(body);
  }

  let response: Response;

  try {
    response = await fetch(`${API_BASE_URL}${endpoint}`, {
      ...fetchOptions,
      headers,
      body: requestBody,
      cache: "no-store",
    });
  } catch {
    throw new ApiError(
      "Unable to connect to the ExamGuard AI server. Check your connection and backend URL.",
      0
    );
  }

  if (response.status === 401 && auth && token === undefined && endpoint !== "/auth/refresh" && endpoint !== "/auth/login" && typeof window !== "undefined" && localStorage.getItem(REFRESH_TOKEN_KEY)) {
    const renewedToken = await refreshAccountToken();
    if (renewedToken) {
      headers.set("Authorization", `Bearer ${renewedToken}`);
      try {
        response = await fetch(`${API_BASE_URL}${endpoint}`, { ...fetchOptions, headers, body: requestBody, cache: "no-store" });
      } catch {
        throw new ApiError("Unable to connect to the ExamGuard AI server. Check your connection and backend URL.", 0);
      }
    }
  }

  if (!response.ok) {
    const detail = await getErrorDetails(response);
    const message = getErrorMessage(detail, response.status);

    if (
      response.status === 401 &&
      /another device|login session is no longer active/i.test(message) &&
      typeof window !== "undefined"
    ) {
      localStorage.removeItem(TOKEN_KEY);
      localStorage.removeItem(REFRESH_TOKEN_KEY);
      localStorage.removeItem("examguard_user");
      for (let index = sessionStorage.length - 1; index >= 0; index -= 1) {
        const key = sessionStorage.key(index);
        if (
          key &&
          (
            key.startsWith("examguard_exam_token_") ||
            key.startsWith("examguard_exam_refresh_") ||
            key.startsWith("examguard_exam_id_")
          )
        ) {
          sessionStorage.removeItem(key);
        }
      }
      window.location.replace("/login?reason=session_replaced");
    }

    throw new ApiError(
      message,
      response.status,
      detail
    );
  }

  if (response.status === 204) {
    return undefined as T;
  }

  const contentType = response.headers.get("content-type") || "";

  if (contentType.includes("application/json")) {
    return (await response.json()) as T;
  }

  return (await response.text()) as T;
}

export const api = {
  get<T>(endpoint: string, options: RequestOptions = {}) {
    return request<T>(endpoint, {
      ...options,
      method: "GET",
    });
  },

  post<T>(
    endpoint: string,
    body?: unknown,
    options: RequestOptions = {}
  ) {
    return request<T>(endpoint, {
      ...options,
      method: "POST",
      body,
    });
  },

  put<T>(
    endpoint: string,
    body?: unknown,
    options: RequestOptions = {}
  ) {
    return request<T>(endpoint, {
      ...options,
      method: "PUT",
      body,
    });
  },

  patch<T>(
    endpoint: string,
    body?: unknown,
    options: RequestOptions = {}
  ) {
    return request<T>(endpoint, {
      ...options,
      method: "PATCH",
      body,
    });
  },

  delete<T>(endpoint: string, options: RequestOptions = {}) {
    return request<T>(endpoint, {
      ...options,
      method: "DELETE",
    });
  },

  upload<T>(
    endpoint: string,
    formData: FormData,
    options: RequestOptions = {}
  ) {
    return request<T>(endpoint, {
      ...options,
      method: "POST",
      body: formData,
    });
  },
};

export default api;
