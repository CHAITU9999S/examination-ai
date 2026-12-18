const CACHE_NAME = "examguard-static-v1";
const STATIC_PREFIX = "/_next/static/";
const ICON_PREFIX = "/icons/";

self.addEventListener("install", () => {
  // Do not skip waiting: an open examination must not be switched to new code.
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys().then((keys) =>
      Promise.all(
        keys
          .filter((key) => key.startsWith("examguard-static-") && key !== CACHE_NAME)
          .map((key) => caches.delete(key)),
      ),
    ),
  );
  // The browser activates an updated worker only after old controlled tabs close.
});

self.addEventListener("fetch", (event) => {
  const request = event.request;
  if (request.method !== "GET" || request.headers.has("range")) return;

  const url = new URL(request.url);
  if (url.origin !== self.location.origin) return;

  const isImmutableNextAsset = url.pathname.startsWith(STATIC_PREFIX);
  const isAppIcon = url.pathname.startsWith(ICON_PREFIX);
  if (!isImmutableNextAsset && !isAppIcon) return;

  event.respondWith(
    caches.open(CACHE_NAME).then(async (cache) => {
      const cached = await cache.match(request);
      if (cached) return cached;

      const response = await fetch(request);
      if (response.ok && (response.type === "basic" || response.type === "default")) {
        await cache.put(request, response.clone());
      }
      return response;
    }),
  );
});
