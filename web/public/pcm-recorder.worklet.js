// Turns the microphone into 16 kHz mono 16-bit samples for live transcription,
// posted about every 100 ms; a "flush" message posts what is left, marked last.
const TARGET_RATE = 16000;
const BATCH = 1600;

class PcmRecorder extends AudioWorkletProcessor {
  constructor() {
    super();
    this.step = sampleRate / TARGET_RATE;
    // Where the next output sample falls; index 0 is the last input sample
    // of the block before, so interpolation runs across blocks.
    this.position = 1;
    this.previous = 0;
    this.batch = new Int16Array(BATCH);
    this.filled = 0;
    this.port.onmessage = () => this.post(true);
  }

  process(inputs) {
    const input = inputs[0]?.[0];
    if (!input) return true;
    while (this.position <= input.length) {
      const index = Math.floor(this.position);
      const fraction = this.position - index;
      const before = index === 0 ? this.previous : input[index - 1];
      const after = index === input.length ? before : input[index];
      this.push(before + (after - before) * fraction);
      this.position += this.step;
    }
    this.position -= input.length;
    this.previous = input[input.length - 1];
    return true;
  }

  push(value) {
    const clamped = Math.max(-1, Math.min(1, value));
    this.batch[this.filled++] = clamped < 0 ? clamped * 0x8000 : clamped * 0x7fff;
    if (this.filled === BATCH) this.post(false);
  }

  post(last) {
    const samples = this.batch.slice(0, this.filled).buffer;
    this.filled = 0;
    this.port.postMessage({ samples, last }, [samples]);
  }
}

registerProcessor("pcm-recorder", PcmRecorder);
