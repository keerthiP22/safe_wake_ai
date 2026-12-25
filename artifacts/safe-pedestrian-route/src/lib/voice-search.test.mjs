import test from "node:test";
import assert from "node:assert/strict";
import {
  getSpeechRecognitionConstructor,
  normalizeSpeechTranscript,
} from "./voice-search.mjs";

test("uses the standard SpeechRecognition API when available", () => {
  class StandardRecognition {}
  class WebkitRecognition {}
  assert.equal(
    getSpeechRecognitionConstructor({
      SpeechRecognition: StandardRecognition,
      webkitSpeechRecognition: WebkitRecognition,
    }),
    StandardRecognition,
  );
});

test("falls back to the WebKit SpeechRecognition API", () => {
  class WebkitRecognition {}
  assert.equal(
    getSpeechRecognitionConstructor({ webkitSpeechRecognition: WebkitRecognition }),
    WebkitRecognition,
  );
});

test("reports unsupported browsers without throwing", () => {
  assert.equal(getSpeechRecognitionConstructor({}), null);
  assert.equal(getSpeechRecognitionConstructor(null), null);
});

test("normalizes speech transcripts and handles empty values", () => {
  assert.equal(normalizeSpeechTranscript("  Dodda   Banahalli  "), "Dodda Banahalli");
  assert.equal(normalizeSpeechTranscript(null), "");
  assert.equal(normalizeSpeechTranscript(42), "42");
});
