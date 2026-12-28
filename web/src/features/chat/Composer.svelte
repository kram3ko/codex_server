<script lang="ts">
  import { ArrowUp, File as FileIcon, ListPlus, Mic, Paperclip, Square, X } from "lucide-svelte";
  import { onDestroy } from "svelte";

  import Spinner from "../../shared/components/Spinner.svelte";
  import { uploadsClient } from "../../shared/lib/clients";
  import { MicrophoneTranscript, transcribeRecording } from "./liveTranscript.svelte";

  import {
    addPending,
    isSendable,
    isUploading,
    removePending,
    settlePending,
    takeMessage,
    type ComposerDraft,
    type OutgoingMessage
  } from "./drafts";

  let {
    busy,
    limited = false,
    draft,
    onsend,
    onqueue,
    oninterrupt
  }: {
    busy: boolean;
    /** Codex's limit is spent: what is sent waits in the queue. */
    limited?: boolean;
    draft: ComposerDraft;
    onsend: (message: OutgoingMessage) => Promise<void>;
    onqueue: (message: OutgoingMessage) => Promise<void>;
    oninterrupt: () => Promise<void>;
  } = $props();

  const FALLBACK_IMAGE = { name: "pasted.png", mime: "image/png" };
  const FALLBACK_FILE = { name: "file", mime: "application/octet-stream" };
  const FALLBACK_AUDIO_MIME = "audio/webm";

  let recorder = $state<MediaRecorder | null>(null);
  let live = $state<MicrophoneTranscript | null>(null);
  let activeStream: MediaStream | null = null;
  let recording = $state(false);
  let starting = $state(false);
  let transcribing = $state(false);
  let destroyed = false;
  // A recording left running after the component is gone keeps the microphone
  // open and the browser indicator lit.
  onDestroy(() => {
    destroyed = true;
    live?.cancel();
    live = null;
    if (recorder && recorder.state !== "inactive") {
      recorder.stop();
    }
    activeStream?.getTracks().forEach((t) => t.stop());
    activeStream = null;
  });

  const uploadingNow = $derived(isUploading(draft));
  const canSend = $derived(!transcribing && isSendable(draft));

  async function send() {
    if (!canSend) return;
    await (limited && !busy ? onqueue : onsend)(takeMessage(draft));
  }

  async function queue() {
    if (!canSend) return;
    await onqueue(takeMessage(draft));
  }

  function keydown(event: KeyboardEvent) {
    if (event.key !== "Enter" || event.shiftKey) return;
    event.preventDefault();
    void (busy && event.altKey ? queue() : send());
  }

  function onpaste(event: ClipboardEvent) {
    const items = event.clipboardData?.items;
    if (!items) return;
    const images = Array.from(items)
      .filter((it) => it.kind === "file" && it.type.startsWith("image/"))
      .map((it) => it.getAsFile())
      .filter((f): f is File => f !== null);
    if (!images.length) return;
    event.preventDefault();
    for (const file of images) void attach(draft, file, FALLBACK_IMAGE, true);
  }

  // `target` is the draft the upload was started in: by the time it finishes
  // another chat may be open.
  async function attach(
    target: ComposerDraft,
    file: File,
    fallback: { name: string; mime: string },
    preview: boolean
  ) {
    const key = `${Date.now()}:${Math.random().toString(36).slice(2, 8)}`;
    addPending(target, {
      key,
      name: file.name,
      previewUrl: preview ? URL.createObjectURL(file) : "",
      status: "uploading"
    });
    try {
      const response = await uploadsClient.uploadOnce({
        filename: file.name || fallback.name,
        mime: file.type || fallback.mime,
        data: new Uint8Array(await file.arrayBuffer())
      });
      if (!response.upload) throw new Error("empty upload response");
      settlePending(target, key, { uploadId: response.upload.id });
    } catch (exc) {
      settlePending(target, key, { error: exc instanceof Error ? exc.message : "upload failed" });
    }
  }

  let fileInput = $state<HTMLInputElement | null>(null);

  function pickFiles() {
    fileInput?.click();
  }

  async function onFilesPicked(event: Event) {
    const input = event.currentTarget as HTMLInputElement;
    const files = Array.from(input.files ?? []);
    input.value = "";
    const target = draft;
    for (const file of files) {
      if (file.type.startsWith("image/")) {
        void attach(target, file, FALLBACK_IMAGE, true);
      } else if (file.type.startsWith("audio/") || file.type.startsWith("video/")) {
        void processAudio(target, file, null);
      } else {
        void attach(target, file, FALLBACK_FILE, false);
      }
    }
  }

  async function toggleMic() {
    if (recording && recorder) {
      recorder.stop();
      return;
    }
    if (recording || starting || transcribing) return;
    // The browser may take a while to grant the microphone; a second press
    // meanwhile must not start another recording.
    starting = true;
    try {
      await startRecording(draft);
    } finally {
      starting = false;
    }
  }

  async function startRecording(target: ComposerDraft) {
    let stream: MediaStream;
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    } catch {
      return;
    }
    // The server hears the words while they are spoken; the recording itself
    // stays with the message. Without the live part the audio is still kept.
    const heard = await MicrophoneTranscript.open(stream).catch(() => null);
    // The chat was left, or the composer closed, while the microphone was
    // being opened: nothing is recorded into a chat no longer on screen.
    if (target !== draft || destroyed) {
      heard?.cancel();
      stream.getTracks().forEach((t) => t.stop());
      return;
    }
    activeStream = stream;
    live = heard;
    const mr = new MediaRecorder(stream);
    const chunks: Blob[] = [];
    mr.ondataavailable = (e) => {
      if (e.data.size > 0) chunks.push(e.data);
    };
    mr.onstop = async () => {
      transcribing = true;
      recording = false;
      recorder = null;
      // The microphone goes off at once; the transcript arrives after.
      const transcript = heard ? heard.finish() : Promise.resolve("");
      stream.getTracks().forEach((t) => t.stop());
      activeStream = null;
      const blob = new Blob(chunks, { type: mr.mimeType || FALLBACK_AUDIO_MIME });
      const text = await transcript;
      live = null;
      await processAudio(target, blob, text);
    };
    recorder = mr;
    recording = true;
    mr.start();
  }

  /** `heard` is what the microphone's live transcript caught; a picked file is transcribed here. */
  async function processAudio(target: ComposerDraft, blob: Blob, heard: string | null) {
    transcribing = true;
    try {
      const mime = (blob.type.split(";")[0] || FALLBACK_AUDIO_MIME).trim();
      const ext = mime.split("/")[1] || "webm";
      const upload = await uploadsClient.uploadOnce({
        filename: `voice.${ext}`,
        mime,
        data: new Uint8Array(await blob.arrayBuffer())
      });
      if (!upload.upload) return;
      const transcript = heard ?? (await transcribeRecording(blob));
      target.text = (target.text + (target.text && transcript ? " " : "") + transcript).trim();
      // Silence with nothing typed, a chat left meanwhile, or files still on
      // their way up: the audio waits in its own draft instead of going out
      // empty, into the open chat, or without those files.
      if (!target.text || target !== draft || isUploading(target)) {
        target.audioUploadIds = [...target.audioUploadIds, upload.upload.id];
        return;
      }
      // A voice message is complete in itself, so it goes out at once.
      await (limited && !busy ? onqueue : onsend)(takeMessage(target, [upload.upload.id]));
    } catch {
      /* The upload itself failed. */
    } finally {
      transcribing = false;
    }
  }
</script>

<form
  class="shrink-0 px-3 pb-3 md:px-6 md:pb-5"
  onsubmit={(e) => {
    e.preventDefault();
    void send();
  }}
>
  <div class="composer glass mx-auto flex max-w-reading flex-col rounded-2xl transition-colors focus-within:border-[var(--color-text-muted)]">
    {#if draft.pending.length}
      <div class="flex flex-wrap gap-2 px-3 pt-3">
        {#each draft.pending as p (p.key)}
          <div class="group relative h-16 overflow-hidden rounded-[var(--radius-control)] border border-[var(--color-border)] bg-[var(--color-surface-2)] {p.previewUrl ? 'w-16' : 'w-44'}" title={p.error ?? p.name}>
            {#if p.previewUrl}
              <img src={p.previewUrl} alt={p.name} class="h-full w-full object-cover {p.status === 'failed' ? 'opacity-40' : ''}" />
            {:else}
              <div class="flex h-full w-full items-center gap-2.5 px-3 {p.status === 'failed' ? 'opacity-40' : ''}">
                <FileIcon size={20} class="shrink-0 text-[var(--color-text-muted)]" />
                <span class="line-clamp-2 break-all text-xs leading-snug">{p.name}</span>
              </div>
            {/if}
            {#if p.status === "uploading"}
              <div class="absolute inset-0 grid place-items-center bg-black/40">
                <Spinner />
              </div>
            {/if}
            {#if p.status === "failed"}
              <div class="absolute inset-x-0 bottom-0 bg-[var(--color-danger)] py-0.5 text-center text-[10px] text-white">failed</div>
            {/if}
            <button
              class="absolute right-0.5 top-0.5 grid size-5 place-items-center rounded-full bg-black/60 text-white opacity-0 transition group-hover:opacity-100 focus-visible:opacity-100"
              title="Remove"
              type="button"
              onclick={() => removePending(draft, p.key)}
            >
              <X size={12} />
            </button>
          </div>
        {/each}
      </div>
    {/if}

    {#if live?.text}
      <p class="live-transcript px-4 pt-3 text-sm italic text-[var(--color-text-muted)]" aria-live="polite">{live.text}</p>
    {/if}

    {#if draft.audioUploadIds.length}
      <div class="px-4 pt-3 text-xs text-[var(--color-text-muted)]">
        {draft.audioUploadIds.length === 1 ? "A voice recording is" : `${draft.audioUploadIds.length} voice recordings are`} attached — add a message to send.
      </div>
    {/if}

    <textarea
      class="max-h-60 min-h-[3rem] w-full resize-none bg-transparent px-4 pb-1 pt-3 text-base leading-6 text-[var(--color-text)] outline-none placeholder:text-[var(--color-text-muted)]"
      style="field-sizing: content"
      rows="1"
      bind:value={draft.text}
      onkeydown={keydown}
      {onpaste}
      placeholder={busy ? "Add to the running reply" : limited ? "Codex is out of limit: this waits in the queue" : "Message Codex"}
    ></textarea>

    <div class="flex items-center gap-1 px-2 pb-2">
      <input bind:this={fileInput} class="hidden" type="file" multiple onchange={onFilesPicked} />
      <button class="icon-btn" title="Attach files" type="button" onclick={pickFiles}>
        <Paperclip size={18} />
      </button>
      <button
        class="icon-btn {recording ? 'animate-pulse bg-[color-mix(in_srgb,var(--color-danger)_14%,transparent)] text-[var(--color-danger)]' : ''}"
        disabled={transcribing || starting}
        title={recording ? "Stop recording" : transcribing ? "Transcribing…" : "Voice message"}
        type="button"
        onclick={toggleMic}
      >
        {#if transcribing}
          <Spinner />
        {:else}
          <Mic size={18} />
        {/if}
      </button>
      <div class="flex-1"></div>
      {#if busy && canSend}
        <button class="icon-btn" title="Send after this reply (Alt+Enter)" type="button" onclick={queue}>
          <ListPlus size={18} />
        </button>
      {/if}
      {#if busy && !draft.text.trim()}
        <button
          class="grid size-8 place-items-center rounded-full bg-[var(--color-text)] text-[var(--color-bg)] transition hover:opacity-85"
          title="Stop"
          type="button"
          onclick={oninterrupt}
        >
          <Square size={13} fill="currentColor" />
        </button>
      {:else}
        <button
          class="grid size-8 place-items-center rounded-full bg-[var(--color-accent)] text-[var(--color-on-accent)] transition hover:brightness-110 disabled:cursor-not-allowed disabled:bg-[var(--color-surface-2)] disabled:text-[var(--color-text-muted)] disabled:hover:brightness-100"
          disabled={!canSend}
          title={uploadingNow ? "Uploading…" : busy ? "Add to the running reply (Enter)" : limited ? "Queue until the limit resets (Enter)" : "Send (Enter)"}
          type="submit"
        >
          {#if limited && !busy}<ListPlus size={17} />{:else}<ArrowUp size={18} />{/if}
        </button>
      {/if}
    </div>
  </div>
</form>
