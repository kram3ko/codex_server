/** Audio as the transcription socket takes it: 16 kHz mono 16-bit samples. */

export const PCM_SAMPLE_RATE = 16_000;
// About 100 ms of audio per frame.
export const PCM_FRAME_SAMPLES = 1_600;

/** Averages the channels into one and turns it into 16-bit samples. */
export function toPcm16(channels: Float32Array[]): Int16Array {
  const length = channels[0]?.length ?? 0;
  const out = new Int16Array(length);
  for (let i = 0; i < length; i++) {
    let sum = 0;
    for (const channel of channels) sum += channel[i] ?? 0;
    const value = Math.max(-1, Math.min(1, sum / channels.length));
    out[i] = value < 0 ? value * 0x8000 : value * 0x7fff;
  }
  return out;
}

export function frames(samples: Int16Array): ArrayBuffer[] {
  const out: ArrayBuffer[] = [];
  for (let start = 0; start < samples.length; start += PCM_FRAME_SAMPLES) {
    out.push(samples.slice(start, start + PCM_FRAME_SAMPLES).buffer);
  }
  return out;
}
