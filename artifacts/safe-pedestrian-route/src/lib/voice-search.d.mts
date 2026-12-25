export type SpeechRecognitionLike = {
  lang: string;
  continuous: boolean;
  interimResults: boolean;
  maxAlternatives: number;
  onstart: ((event?: unknown) => void) | null;
  onresult: ((event: any) => void) | null;
  onerror: ((event: any) => void) | null;
  onend: ((event?: unknown) => void) | null;
  start(): void;
  stop(): void;
};

export type SpeechRecognitionConstructor = new () => SpeechRecognitionLike;

export function getSpeechRecognitionConstructor(
  scope?: unknown,
): SpeechRecognitionConstructor | null;

export function normalizeSpeechTranscript(value: unknown): string;
