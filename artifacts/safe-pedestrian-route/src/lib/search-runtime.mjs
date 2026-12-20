const DEFAULT_TIMEOUT_MS = 30_000;

export async function fetchWithDeadline(
  fetchImpl,
  input,
  init = {},
  timeoutMs = DEFAULT_TIMEOUT_MS,
) {
  const controller = new AbortController();
  const upstreamSignal = init?.signal;
  let onAbort;

  if (upstreamSignal?.aborted) {
    controller.abort(upstreamSignal.reason);
  } else if (upstreamSignal) {
    onAbort = () => controller.abort(upstreamSignal.reason);
    upstreamSignal.addEventListener("abort", onAbort, { once: true });
  }

  const timeout = setTimeout(() => {
    controller.abort(new DOMException("The request exceeded its deadline.", "TimeoutError"));
  }, Math.max(1, Number(timeoutMs) || DEFAULT_TIMEOUT_MS));

  try {
    return await fetchImpl(input, {
      ...init,
      signal: controller.signal,
    });
  } catch (error) {
    if (controller.signal.aborted && !upstreamSignal?.aborted) {
      throw new Error("The request timed out. Please try again.");
    }
    throw error;
  } finally {
    clearTimeout(timeout);
    if (upstreamSignal && onAbort) {
      upstreamSignal.removeEventListener("abort", onAbort);
    }
  }
}


export function normalizeNearbyCategoryQuery(query) {
  return String(query ?? "")
    .toLocaleLowerCase()
    .replace(/[^a-z0-9]+/g, " ")
    .replace(/\b(?:near|around)\s+(?:me|here|my location)\b/g, " ")
    .replace(/\b(?:nearby|closest|nearest)\b/g, " ")
    .replace(/\bclose\s+by\b/g, " ")
    .replace(/\s+/g, " ")
    .trim();
}

export function searchCacheKey(query, near = null, offlineMode = false) {
  const normalizedQuery = String(query ?? "")
    .trim()
    .toLocaleLowerCase()
    .replace(/\s+/g, " ");
  const latitude = Number(near?.latitude);
  const longitude = Number(near?.longitude);
  const locationKey =
    Number.isFinite(latitude) && Number.isFinite(longitude)
      ? `${latitude.toFixed(5)},${longitude.toFixed(5)}`
      : "no-location";
  return [normalizedQuery, locationKey, offlineMode ? "offline" : "online"].join("|");
}

export function getFreshCachedSearch(cache, key, now = Date.now()) {
  if (!(cache instanceof Map)) return null;
  const entry = cache.get(key);
  if (!entry) return null;
  if (!Number.isFinite(entry.expiresAt) || entry.expiresAt <= now) {
    cache.delete(key);
    return null;
  }
  return Array.isArray(entry.results) ? entry.results : null;
}

export function publishLocalSuggestions(results, signal, publish) {
  if (signal?.aborted || typeof publish !== "function") return false;
  publish(Array.isArray(results) ? results : []);
  return true;
}
