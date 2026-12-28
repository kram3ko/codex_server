import { ConnectError } from "@connectrpc/connect";

import { CallRole, type CallEvent } from "../../gen/codex/v1/call_pb";
import { callClient } from "../../shared/lib/clients";
import { addPiece, type CallLine } from "./callTranscript";

// The voice service expects its events channel under this name in the offer.
const EVENTS_CHANNEL = "oai-events";
// Candidates gathered by then go in the offer; the rest are not waited for.
const ICE_GATHER_MS = 3000;
const MIC_DENIED = "NotAllowedError";
// The server ends the call itself so the last words are saved; if it cannot, the stream is cut.
const HANG_UP_GRACE_MS = 5000;

export type CallStatus = "connecting" | "live" | "ended";

function iceGathered(pc: RTCPeerConnection): Promise<void> {
  return new Promise((resolve) => {
    if (pc.iceGatheringState === "complete") return resolve();
    pc.addEventListener("icegatheringstatechange", () => {
      if (pc.iceGatheringState === "complete") resolve();
    });
    setTimeout(resolve, ICE_GATHER_MS);
  });
}

function describe(err: unknown): string {
  if (err instanceof ConnectError) return err.rawMessage;
  if (err instanceof DOMException && err.name === MIC_DENIED) return "Microphone access was denied";
  return err instanceof Error ? err.message : "The call failed";
}

/** One voice conversation with Codex: the microphone, the WebRTC link and what is said. */
export class VoiceCall {
  status = $state<CallStatus>("connecting");
  muted = $state(false);
  agentWorking = $state(false);
  lines = $state<CallLine[]>([]);
  error = $state("");

  readonly chatId: bigint;
  readonly #onEnded: () => void;
  readonly #hangUp = new AbortController();
  readonly #speaker = new Audio();
  #pc: RTCPeerConnection | null = null;
  #mic: MediaStream | null = null;

  constructor(chatId: bigint, onEnded: () => void) {
    this.chatId = chatId;
    this.#onEnded = onEnded;
  }

  async start(): Promise<void> {
    try {
      const mic = await navigator.mediaDevices.getUserMedia({ audio: true });
      this.#mic = mic;
      // Hang-up and mute may come while the browser still asks for the microphone.
      if (this.#hangUp.signal.aborted) return;
      for (const track of mic.getAudioTracks()) track.enabled = !this.muted;
      const pc = new RTCPeerConnection();
      this.#pc = pc;
      for (const track of mic.getAudioTracks()) pc.addTrack(track, mic);
      pc.createDataChannel(EVENTS_CHANNEL);
      pc.ontrack = (e) => {
        this.#speaker.srcObject = e.streams[0] ?? new MediaStream([e.track]);
        void this.#speaker.play();
      };
      pc.onconnectionstatechange = () => {
        if (pc.connectionState === "connected") this.status = "live";
        if (pc.connectionState === "failed") {
          this.error = "The connection was lost";
          this.#cut();
        }
      };
      await pc.setLocalDescription(await pc.createOffer());
      await iceGathered(pc);
      const offer = pc.localDescription?.sdp ?? "";
      for await (const event of callClient.startCall({ chatId: this.chatId, sdp: offer }, { signal: this.#hangUp.signal })) {
        await this.#on(pc, event);
      }
    } catch (err) {
      if (!this.#hangUp.signal.aborted) this.error = describe(err);
    } finally {
      this.#finish();
    }
  }

  hangUp(): void {
    if (this.status === "ended") return;
    for (const track of this.#mic?.getTracks() ?? []) track.stop();
    const cut = setTimeout(() => this.#cut(), HANG_UP_GRACE_MS);
    callClient.endCall({ chatId: this.chatId }).catch(() => this.#cut());
    this.#hangUp.signal.addEventListener("abort", () => clearTimeout(cut));
    if (this.status === "connecting") this.#cut();
  }

  #cut(): void {
    this.#hangUp.abort();
  }

  toggleMute(): void {
    this.muted = !this.muted;
    for (const track of this.#mic?.getAudioTracks() ?? []) track.enabled = !this.muted;
  }

  async #on(pc: RTCPeerConnection, event: CallEvent): Promise<void> {
    const kind = event.kind;
    switch (kind.case) {
      case "answer":
        await pc.setRemoteDescription({ type: "answer", sdp: kind.value.sdp });
        break;
      case "transcript": {
        const speaker = kind.value.role === CallRole.USER ? "you" : "codex";
        this.lines = addPiece(this.lines, speaker, kind.value.text, kind.value.done);
        break;
      }
      case "agent":
        this.agentWorking = kind.value.working;
        break;
      case "ended":
      case undefined:
        break;
    }
  }

  #finish(): void {
    if (this.status === "ended") return;
    this.#cut();
    this.status = "ended";
    this.agentWorking = false;
    for (const track of this.#mic?.getTracks() ?? []) track.stop();
    this.#pc?.close();
    this.#speaker.srcObject = null;
    this.#onEnded();
  }
}
