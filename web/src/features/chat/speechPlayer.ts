import type { chatClient } from "../../shared/lib/clients";

// A voice reply heard while its text is still being written: each spoken part
// is a small MP3 of its own, played the moment the one before it ends. The
// whole reply is attached to the message as a file once it is all said.
export class SpeechPlayer {
  private abort: AbortController | null = null;
  private readonly waiting: string[] = [];
  private playing: { audio: HTMLAudioElement; url: string } | null = null;

  constructor(private readonly client: typeof chatClient) {}

  listen(turnId: bigint): void {
    this.stop();
    const abort = new AbortController();
    this.abort = abort;
    void this.receive(turnId, abort.signal);
  }

  stop(): void {
    this.abort?.abort();
    this.abort = null;
    if (this.playing) {
      this.playing.audio.pause();
      URL.revokeObjectURL(this.playing.url);
      this.playing = null;
    }
    for (const url of this.waiting.splice(0)) URL.revokeObjectURL(url);
  }

  private async receive(turnId: bigint, signal: AbortSignal): Promise<void> {
    try {
      for await (const chunk of this.client.listenSpeech({ turnId }, { signal })) {
        this.waiting.push(URL.createObjectURL(new Blob([new Uint8Array(chunk.audio)], { type: "audio/mpeg" })));
        if (!this.playing) this.playNext();
      }
    } catch {
      // Stopped, or the speech is gone: the reply's file still comes with the message.
    }
  }

  private playNext(): void {
    const url = this.waiting.shift();
    if (!url) {
      this.playing = null;
      return;
    }
    const audio = new Audio(url);
    const current = { audio, url };
    this.playing = current;
    const next = () => {
      if (this.playing !== current) return;
      URL.revokeObjectURL(url);
      this.playNext();
    };
    audio.addEventListener("ended", next, { once: true });
    audio.addEventListener("error", next, { once: true });
    audio.play().catch(next);
  }
}
