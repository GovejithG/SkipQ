// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import VoiceMic, { recordingMimeType } from "./VoiceMic";
import { extractVoice, replyVoice, VoiceFailure } from "./api";

vi.mock("./api", async (importOriginal) => ({
  ...await importOriginal<typeof import("./api")>(),
  extractVoice: vi.fn(),
  replyVoice: vi.fn(),
}));

const order = {
  items: [{ item_id: "tea", quantity: 1, modifiers: [] }],
  detected_language: "hi-IN", confidence_score: 0.7,
  voice_request_id: "voice-id", clarification_required: false, low_confidence: true,
};

const stopTrack = vi.fn();
const resume = vi.fn(async () => {});
const play = vi.fn();
const getUserMedia = vi.fn();
const unlink = vi.fn();
let recorded = 0;

const stream = { getTracks: () => [{ stop: stopTrack }] };

class AudioStub {
  state = "suspended";
  destination = {};
  async resume() {
    await resume();
    this.state = "running";
  }
  async close() { this.state = "closed"; }
  createMediaStreamSource() { return { connect: vi.fn(), disconnect: unlink }; }
  createBiquadFilter() { return { frequency: { value: 0 }, connect: vi.fn(), disconnect: unlink }; }
  createMediaStreamDestination() { return { stream }; }
  async decodeAudioData() { return {}; }
  createBufferSource() { return { connect: vi.fn(), start: play, disconnect: vi.fn() }; }
}

class RecorderStub {
  static isTypeSupported() { return true; }
  state = "inactive";
  mimeType: string;
  onstop?: () => void;
  ondataavailable?: (event: { data: Blob }) => void;
  constructor(_stream: unknown, opts: { mimeType: string }) { this.mimeType = opts.mimeType; }
  start() { this.state = "recording"; recorded += 1; }
  stop() {
    this.state = "inactive";
    this.ondataavailable?.({ data: new Blob(["test audio"], { type: this.mimeType }) });
    this.onstop?.();
  }
}

let root: Root;
let host: HTMLDivElement;
let onFallback: ReturnType<typeof vi.fn>;
let onResult: ReturnType<typeof vi.fn>;

async function mount() {
  await act(async () => root.render(<VoiceMic onResult={onResult} onFallback={onFallback} />));
  return host.querySelector("button")!;
}

async function key(target: HTMLElement, type: "keydown" | "keyup") {
  await act(async () => {
    target.dispatchEvent(new KeyboardEvent(type, { key: " ", bubbles: true }));
  });
}

beforeEach(() => {
  vi.resetAllMocks();
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  Object.defineProperty(navigator, "mediaDevices", {
    value: { getUserMedia }, configurable: true,
  });
  vi.stubGlobal("AudioContext", AudioStub);
  vi.stubGlobal("MediaRecorder", RecorderStub);
  resume.mockResolvedValue(undefined);
  getUserMedia.mockResolvedValue(stream);
  vi.mocked(extractVoice).mockResolvedValue(order);
  vi.mocked(replyVoice).mockResolvedValue(new ArrayBuffer(16));
  recorded = 0;
  host = document.createElement("div");
  document.body.append(host);
  root = createRoot(host);
  onFallback = vi.fn();
  onResult = vi.fn();
});

afterEach(async () => {
  await act(async () => root.unmount());
  host.remove();
  Reflect.deleteProperty(navigator, "mediaDevices");
  vi.unstubAllGlobals();
});

describe("VoiceMic", () => {
  it("detects the actual recorder format with Android and iOS preferences", () => {
    expect(recordingMimeType("Android Chrome", () => true)).toBe("audio/webm;codecs=opus");
    expect(recordingMimeType("iPhone Safari", () => true)).toBe("audio/mp4");
    expect(recordingMimeType("Android Chrome", (type) => type === "audio/mp4")).toBe("audio/mp4");
    expect(recordingMimeType("iPhone Safari", () => false)).toBeUndefined();
  });

  it("requests permission on hold, unlocks audio first, and submits on release", async () => {
    const button = await mount();
    expect(button.dataset.permission).toBe("idle");
    expect(getUserMedia).not.toHaveBeenCalled();
    expect(host.textContent).toContain("Voice is used only to take your order and is not saved.");
    await key(button, "keydown");
    expect(button.dataset.permission).toBe("granted");
    expect(resume.mock.invocationCallOrder[0]).toBeLessThan(getUserMedia.mock.invocationCallOrder[0]);
    expect(recorded).toBe(1);
    await key(button, "keyup");
    expect(vi.mocked(extractVoice).mock.calls[0][0].type).toBe("audio/webm;codecs=opus");
    expect(onResult).toHaveBeenCalledWith(order);
    expect(play).toHaveBeenCalledOnce();
    expect(stopTrack).toHaveBeenCalled();
  });

  it("drops a stream if the customer releases before permission resolves", async () => {
    let grant: (input: typeof stream) => void = () => {};
    getUserMedia.mockImplementation(() => new Promise((resolve) => { grant = resolve; }));
    const button = await mount();
    await key(button, "keydown");
    await key(button, "keyup");
    await act(async () => grant(stream));
    expect(recorded).toBe(0);
    expect(stopTrack).toHaveBeenCalled();
    expect(extractVoice).not.toHaveBeenCalled();
  });

  it("opens tap fallback when permission is denied or recording APIs are unavailable", async () => {
    getUserMedia.mockRejectedValue(new DOMException("denied", "NotAllowedError"));
    const button = await mount();
    await key(button, "keydown");
    expect(button.dataset.permission).toBe("denied");
    expect(onFallback).toHaveBeenCalledWith(expect.stringContaining("Microphone access is off"));
    vi.stubGlobal("MediaRecorder", undefined);
    await key(button, "keydown");
    expect(button.dataset.permission).toBe("unsupported");
    expect(onFallback).toHaveBeenCalledTimes(2);
  });

  it.each([
    ["VOICE_DAILY_CAP_REACHED", "unavailable for this shop today"],
    ["VOICE_TIMEOUT", "took too long"],
  ])("opens tap fallback when the API reports %s", async (code, phrase) => {
    vi.mocked(extractVoice).mockRejectedValue(new VoiceFailure(code));
    const button = await mount();
    await key(button, "keydown");
    await key(button, "keyup");
    expect(onFallback).toHaveBeenCalledWith(expect.stringContaining(phrase));
    expect(onResult).not.toHaveBeenCalled();
  });
});
