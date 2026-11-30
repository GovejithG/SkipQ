export type VoiceLine = { item_id: string; quantity: number; modifiers: string[] };

export type VoiceResult = {
  items: VoiceLine[];
  detected_language: string;
  confidence_score: number;
  voice_request_id: string;
  clarification_required: boolean;
  low_confidence: boolean;
};

export class VoiceFailure extends Error {
  constructor(readonly code: string) {
    super(code);
  }
}

async function voiceFetch(path: string, init: RequestInit, parent: AbortSignal) {
  const request = new AbortController();
  const cancel = () => request.abort();
  const timer = window.setTimeout(cancel, 3000);
  parent.addEventListener("abort", cancel, { once: true });
  if (parent.aborted) cancel();

  try {
    const response = await fetch(path, {
      ...init,
      credentials: "include",
      signal: request.signal,
    });
    if (!response.ok) {
      const body = (await response.json().catch(() => null)) as { code?: string } | null;
      throw new VoiceFailure(body?.code ?? "VOICE_UNAVAILABLE");
    }
    const audio = response.headers.get("content-type")?.startsWith("audio/");
    return audio ? await response.arrayBuffer() : await response.json();
  } catch (error) {
    if (request.signal.aborted && !parent.aborted) throw new VoiceFailure("VOICE_TIMEOUT");
    throw error;
  } finally {
    window.clearTimeout(timer);
    parent.removeEventListener("abort", cancel);
  }
}

export async function extractVoice(blob: Blob, signal: AbortSignal): Promise<VoiceResult> {
  const audio = new FormData();
  const type = blob.type.split(";")[0];
  const extension = ({ "audio/mp4": "m4a", "audio/webm": "webm", "audio/ogg": "ogg", "audio/wav": "wav" })[type];
  audio.append("audio", blob, "clip." + (extension ?? "audio"));
  return voiceFetch("/api/order/voice/extract", {
    method: "POST",
    headers: { "X-SkipQ-CSRF": "1", "Idempotency-Key": crypto.randomUUID() },
    body: audio,
  }, signal);
}

export async function replyVoice(voiceRequestId: string, signal: AbortSignal): Promise<ArrayBuffer | { text: string }> {
  return voiceFetch("/api/order/voice/reply", {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-SkipQ-CSRF": "1" },
    body: JSON.stringify({ voice_request_id: voiceRequestId, template: "check_order" }),
  }, signal);
}

export function fallbackText(error: unknown): string {
  const code = error instanceof VoiceFailure ? error.code : "";
  if (!navigator.onLine) return "You’re offline. Use the saved menu to choose items.";
  if (code === "VOICE_DAILY_CAP_REACHED") return "Voice is unavailable for this shop today. You can tap to order.";
  if (code === "VOICE_TIMEOUT") return "Voice took too long. You can tap to order.";
  if (code === "INVALID_CREDENTIALS") return "The ordering session expired. Reopen the shop’s order link.";
  return "Voice couldn’t read that order. You can tap to order.";
}
