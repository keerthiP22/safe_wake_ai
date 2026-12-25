/** Return the browser's supported SpeechRecognition constructor, if any. */
export function getSpeechRecognitionConstructor(scope = globalThis) {
  if (!scope || (typeof scope !== "object" && typeof scope !== "function")) {
    return null;
  }
  const Constructor = scope.SpeechRecognition ?? scope.webkitSpeechRecognition;
  return typeof Constructor === "function" ? Constructor : null;
}

/** Normalize a speech transcript before placing it into the destination field. */
export function normalizeSpeechTranscript(value) {
  return String(value ?? "").replace(/\\s+/g, " ").trim();
}
