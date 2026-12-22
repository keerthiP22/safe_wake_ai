export type SearchResultLike = {
  place_name: string;
  latitude: number;
  longitude: number;
  [key: string]: unknown;
};

export type SearchCacheEntry<T> = {
  expiresAt: number;
  results: T[];
};

export function fetchWithDeadline(
  fetchImpl: typeof fetch,
  input: RequestInfo | URL,
  init?: RequestInit,
  timeoutMs?: number,
): Promise<Response>;

export function normalizeNearbyCategoryQuery(query: string): string;

export function searchCacheKey(
  query: string,
  near?: { latitude: number; longitude: number } | null,
  offlineMode?: boolean,
): string;

export function getFreshCachedSearch<T>(
  cache: Map<string, SearchCacheEntry<T>>,
  key: string,
  now?: number,
): T[] | null;

export function publishLocalSuggestions<T>(
  results: T[],
  signal: AbortSignal,
  publish: (results: T[]) => void,
): boolean;
