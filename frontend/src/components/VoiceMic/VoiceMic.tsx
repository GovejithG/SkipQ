import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import { extractVoice, fallbackText, replyVoice, VoiceFailure, type VoiceResult } from "./api";

type Permission = "idle" | "granted" | "denied" | "unsupported";
type Capture = {
  recorder: MediaRecorder;
  streams: MediaStream[];
  chunks: Blob[];
  timer: number;
  discarded: boolean;
};

type Props = {
  onResult: (result: VoiceResult) => void;
  onFallback: (message: string) => void;
  speakReplies?: boolean;
  onAnalyser?: (node: AnalyserNode | null) => void;
  buttonClassName?: string;
  decoration?: ReactNode;
};

// Leave room for the recorder to flush its final codec frame within the 20-second cap.
const CAPTURE_MS = 19_750;

export function recordingMimeType(userAgent: string, supported: (type: string) => boolean, touchPoints = 0) {
  const mp4 = "audio/mp4";
  const webm = "audio/webm;codecs=opus";
  const ios = /iPhone|iPad|iPod/i.test(userAgent) ||
    (/Macintosh.*Safari/i.test(userAgent) && touchPoints > 1);
  return (ios ? [mp4, webm, "audio/ogg;codecs=opus"] : [webm, mp4, "audio/ogg;codecs=opus"])
    .find(supported);
}

function stopTracks(streams: MediaStream[]) {
  for (const stream of streams) {
    for (const track of stream.getTracks()) track.stop();
  }
}

export default function VoiceMic({ onResult, onFallback, speakReplies = true, onAnalyser, buttonClassName, decoration }: Props) {
  const privacyId = useId();
  const [permission, setPermission] = useState<Permission>("idle");
  const [status, setStatus] = useState<"idle" | "recording" | "processing">("idle");
  const [textReply, setTextReply] = useState("");
  const held = useRef(false);
  const requesting = useRef(false);
  const stopping = useRef(false);
  const mounted = useRef(false);
  const fallback = useRef(onFallback);
  const meter = useRef(onAnalyser);
  const capture = useRef<Capture | null>(null);
  const transport = useRef<AbortController | null>(null);
  const audioContext = useRef<AudioContext | null>(null);

  function release(discard = false) {
    held.current = false;
    const current = capture.current;
    if (!current) return;
    capture.current = null;
    if (mounted.current) meter.current?.(null);
    current.discarded = discard;
    window.clearTimeout(current.timer);
    if (current.recorder.state !== "inactive") {
      stopping.current = !discard;
      current.recorder.stop();
    }
    stopTracks(current.streams);
    if (mounted.current) setStatus(discard ? "idle" : "processing");
  }

  useEffect(() => { fallback.current = onFallback; }, [onFallback]);
  useEffect(() => { meter.current = onAnalyser; }, [onAnalyser]);

  useEffect(() => {
    mounted.current = true;
    const offline = () => {
      release(true);
      transport.current?.abort();
      fallback.current("You’re offline. Use the saved menu to choose items.");
    };
    window.addEventListener("offline", offline);
    return () => {
      mounted.current = false;
      window.removeEventListener("offline", offline);
      release(true);
      transport.current?.abort();
      if (audioContext.current && audioContext.current.state !== "closed") {
        void audioContext.current.close();
      }
      audioContext.current = null;
    };
  }, []);

  async function submit(blob: Blob) {
    if (!mounted.current) return;
    if (!blob.size) {
      setStatus("idle");
      onFallback("Nothing was recorded. Try holding the mic or tap to order.");
      return;
    }
    const attempt = new AbortController();
    transport.current = attempt;
    setStatus("processing");
    try {
      const result = await extractVoice(blob, attempt.signal);
      if (!mounted.current || attempt.signal.aborted) return;
      onResult(result);
      if (result.clarification_required) {
        onFallback("Choose the item you meant from the menu.");
        return;
      }
      if (!speakReplies) return;
      try {
        const confirmation = await replyVoice(result.voice_request_id, attempt.signal);
        if (!mounted.current || attempt.signal.aborted) return;
        const context = audioContext.current;
        if (confirmation instanceof ArrayBuffer && context?.state === "running") {
          const audio = await context.decodeAudioData(confirmation);
          if (!mounted.current || attempt.signal.aborted) return;
          const source = context.createBufferSource();
          source.buffer = audio;
          source.connect(context.destination);
          source.start();
          source.onended = () => source.disconnect();
        } else {
          setTextReply(confirmation instanceof ArrayBuffer ? "Please check your order." : confirmation.text);
        }
      } catch (error) {
        if (mounted.current && !attempt.signal.aborted) {
          setTextReply("Please check your order.");
          if (error instanceof VoiceFailure && error.code === "VOICE_TIMEOUT") onFallback(fallbackText(error));
        }
      }
    } catch (error) {
      if (mounted.current && !attempt.signal.aborted) onFallback(fallbackText(error));
    } finally {
      if (transport.current === attempt) transport.current = null;
      if (mounted.current) setStatus("idle");
    }
  }

  async function start() {
    if (held.current || requesting.current || stopping.current || transport.current) return;
    setTextReply("");
    const hasCapture = typeof navigator.mediaDevices?.getUserMedia === "function" &&
      typeof MediaRecorder !== "undefined" && typeof MediaRecorder.isTypeSupported === "function" &&
      typeof AudioContext !== "undefined";
    const mime = hasCapture
      ? recordingMimeType(navigator.userAgent, (type) => MediaRecorder.isTypeSupported(type), navigator.maxTouchPoints)
      : undefined;
    if (!mime) {
      setPermission("unsupported");
      onFallback("Voice recording isn’t available here. You can tap to order.");
      return;
    }

    held.current = true;
    requesting.current = true;
    const streams: MediaStream[] = [];
    try {
      const context = audioContext.current ?? new AudioContext();
      audioContext.current = context;
      // This call must happen inside the gesture, before waiting for permission.
      if (context.state === "suspended") void context.resume().catch(() => {});
      const input = await navigator.mediaDevices.getUserMedia({
        audio: { echoCancellation: true, noiseSuppression: true, channelCount: 1 },
      });
      streams.push(input);
      if (!mounted.current) {
        stopTracks(streams);
        return;
      }
      setPermission("granted");
      if (!held.current) {
        stopTracks(streams);
        return;
      }

      const source = context.createMediaStreamSource(input);
      const filter = context.createBiquadFilter();
      filter.type = "highpass";
      filter.frequency.value = 80;
      const output = context.createMediaStreamDestination();
      source.connect(filter);
      filter.connect(output);
      streams.push(output.stream);
      const analyser = meter.current ? context.createAnalyser() : undefined;
      if (analyser) {
        analyser.fftSize = 512;
        filter.connect(analyser);
      }

      const recorder = new MediaRecorder(output.stream, { mimeType: mime });
      const current: Capture = { recorder, streams, chunks: [], timer: 0, discarded: false };
      recorder.ondataavailable = (event) => {
        if (!current.discarded && event.data.size) current.chunks.push(event.data);
      };
      recorder.onerror = () => {
        release(true);
        onFallback("Voice recording stopped unexpectedly. You can tap to order.");
      };
      recorder.onstop = () => {
        stopping.current = false;
        source.disconnect();
        filter.disconnect();
        analyser?.disconnect();
        stopTracks(streams);
        if (!current.discarded) {
          const type = recorder.mimeType || current.chunks[0]?.type || mime;
          const clip = new Blob(current.chunks, { type });
          current.chunks.length = 0;
          void submit(clip);
        }
      };
      recorder.start();
      capture.current = current;
      if (analyser) meter.current?.(analyser);
      current.timer = window.setTimeout(() => release(), CAPTURE_MS);
      setStatus("recording");
    } catch (error) {
      held.current = false;
      stopTracks(streams);
      if (!mounted.current) return;
      const denied = error instanceof DOMException &&
        (error.name === "NotAllowedError" || error.name === "SecurityError");
      setPermission(denied ? "denied" : "unsupported");
      onFallback(denied
        ? "Microphone access is off. You can tap to order."
        : "Voice recording isn’t available here. You can tap to order.");
    } finally {
      requesting.current = false;
    }
  }

  return (
    <section className="space-y-2">
      <button
        type="button"
        className={buttonClassName ?? "min-h-14 w-full touch-none rounded-xl bg-slate-900 px-4 text-lg font-semibold text-white disabled:opacity-60"}
        aria-describedby={privacyId}
        aria-pressed={status === "recording"}
        disabled={status === "processing"}
        data-permission={permission}
        onPointerDown={(event) => {
          if (event.button !== 0) return;
          event.currentTarget.setPointerCapture?.(event.pointerId);
          void start();
        }}
        onPointerUp={() => release()}
        onPointerCancel={() => release(true)}
        onLostPointerCapture={() => { if (held.current) release(true); }}
        onContextMenu={(event) => event.preventDefault()}
        onKeyDown={(event) => {
          if (event.key !== " " && event.key !== "Enter") return;
          event.preventDefault();
          if (!event.repeat) void start();
        }}
        onKeyUp={(event) => {
          if (event.key !== " " && event.key !== "Enter") return;
          event.preventDefault();
          release();
        }}
        onBlur={() => { if (held.current) release(true); }}
      >
        {decoration}
        {status === "recording" ? "Release to send" : status === "processing" ? "Checking your order…" : "Hold to Speak"}
      </button>
      <p id={privacyId} className="text-sm text-slate-600">Voice is used only to take your order and is not saved.</p>
      {textReply && <p role="status">{textReply}</p>}
    </section>
  );
}
