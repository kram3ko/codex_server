/** Speech to text through the server's transcription socket.

The microphone streams while it records, so the words show as they are said;
a picked recording is decoded by the browser and sent the same way. */

import { PCM_SAMPLE_RATE, frames, toPcm16 } from "./pcm";

const WORKLET_URL = "/pcm-recorder.worklet.js";
const SOCKET_PATH = "/api/voice/transcribe";
const END = JSON.stringify({ type: "end" });

type LiveEvent = { type: "partial" | "final" | "done" | "error"; text: string };
type Batch = { samples: ArrayBuffer; last: boolean };

class TranscriptSocket {
  /** Everything heard so far, the words still being decided included. */
  text = $state("");

  readonly transcript: Promise<string>;
  #finals: string[] = [];
  #partial = "";
  readonly #socket: WebSocket;
  // What came before the socket opened goes out once it has.
  #waiting: (ArrayBuffer | string)[] = [];

  constructor() {
    const scheme = location.protocol === "https:" ? "wss" : "ws";
    const socket = new WebSocket(`${scheme}://${location.host}${SOCKET_PATH}`);
    this.#socket = socket;
    this.transcript = new Promise((resolve) => {
      socket.onmessage = (message) => {
        const event = JSON.parse(String(message.data)) as LiveEvent;
        if (event.type === "done") resolve(event.text.trim());
        else if (event.type === "error") resolve("");
        else this.#heard(event);
      };
      socket.onclose = () => resolve("");
      socket.onerror = () => resolve("");
    });
    socket.onopen = () => {
      for (const data of this.#waiting) socket.send(data);
      this.#waiting = [];
    };
  }

  send(data: ArrayBuffer | string): void {
    if (this.#socket.readyState === WebSocket.CONNECTING) this.#waiting.push(data);
    else if (this.#socket.readyState === WebSocket.OPEN) this.#socket.send(data);
  }

  /** The full transcript, or "" if it could not be had. */
  end(): Promise<string> {
    this.send(END);
    return this.transcript;
  }

  close(): void {
    this.#socket.close();
  }

  #heard(event: LiveEvent): void {
    if (event.type === "final") {
      if (event.text) this.#finals.push(event.text);
      this.#partial = "";
    } else {
      this.#partial = event.text;
    }
    this.text = [...this.#finals, this.#partial].filter(Boolean).join(" ");
  }
}

/** The microphone, heard while it records. */
export class MicrophoneTranscript {
  readonly #socket = new TranscriptSocket();
  readonly #context: AudioContext;
  readonly #recorder: AudioWorkletNode;

  private constructor(context: AudioContext, recorder: AudioWorkletNode) {
    this.#context = context;
    this.#recorder = recorder;
    recorder.port.onmessage = (message: MessageEvent<Batch>) => {
      this.#socket.send(message.data.samples);
      if (message.data.last) void this.#socket.end();
    };
  }

  get text(): string {
    return this.#socket.text;
  }

  static async open(stream: MediaStream): Promise<MicrophoneTranscript> {
    const context = new AudioContext();
    await context.audioWorklet.addModule(WORKLET_URL);
    const recorder = new AudioWorkletNode(context, "pcm-recorder");
    context.createMediaStreamSource(stream).connect(recorder);
    return new MicrophoneTranscript(context, recorder);
  }

  /** Stops listening; the full transcript, or "" if it could not be had. */
  finish(): Promise<string> {
    this.#recorder.port.postMessage("flush");
    return this.#socket.transcript.finally(() => this.#stopAudio());
  }

  cancel(): void {
    this.#stopAudio();
    this.#socket.close();
  }

  #stopAudio(): void {
    this.#recorder.disconnect();
    void this.#context.close();
  }
}

/** A picked recording; the browser decodes it at the socket's rate. */
export async function transcribeRecording(file: Blob): Promise<string> {
  let audio: AudioBuffer;
  try {
    // Decoding resamples to the context's own rate.
    audio = await new OfflineAudioContext(1, 1, PCM_SAMPLE_RATE).decodeAudioData(await file.arrayBuffer());
  } catch {
    return "";
  }
  const channels = Array.from({ length: audio.numberOfChannels }, (_, i) => audio.getChannelData(i));
  const socket = new TranscriptSocket();
  for (const frame of frames(toPcm16(channels))) socket.send(frame);
  return socket.end();
}
