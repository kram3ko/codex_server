<script lang="ts">
  import { FileDown } from "lucide-svelte";

  import type { Attachment as ChatAttachment } from "../../gen/codex/v1/chat_pb";
  import HistoricalFile from "./HistoricalFile.svelte";

  // Streamed ToolResult attachments — server rewrites image_generation
  // file paths to `/api/generated/<path>`, under the session cookie's path;
  // others arrive as http(s) URLs. Both render directly without presigned hop.
  let { attachment }: { attachment: ChatAttachment } = $props();
  const url = $derived(attachment.source);
  // Strict allowlist: arbitrary local paths (`/tmp/...`) leaked from tools
  // would render as broken <img> — placeholder safer. http(s) — external;
  // data: — inline screenshots.
  const failed = $derived(
    !/^(https?:\/\/|\/api\/generated\/|data:image\/)/.test(attachment.source),
  );
</script>

{#if attachment.kind === "file" && /^upload:[1-9]\d*$/.test(url)}
  <HistoricalFile uploadId={Number(url.slice(7))} />
{:else if failed}
  <div class="rounded-md border border-[var(--color-border)] p-3 text-sm text-[var(--color-danger)]">
    Attachment unavailable
  </div>
{:else if attachment.kind === "image"}
  <figure class="overflow-hidden rounded-md border border-[var(--color-border)] bg-[var(--color-surface)]">
    <a href={url} target="_blank" rel="noopener noreferrer" aria-label="Open full-size image">
      <img class="max-h-96 w-full cursor-zoom-in object-contain transition hover:opacity-90" src={url} alt={attachment.caption || "attachment"} />
    </a>
    {#if attachment.caption}
      <figcaption class="border-t border-[var(--color-border)] px-3 py-2 text-xs text-[var(--color-text-muted)]">{attachment.caption}</figcaption>
    {/if}
  </figure>
{:else if attachment.kind === "audio"}
  <audio class="w-full" controls src={url}></audio>
{:else}
  <a class="inline-flex items-center gap-2 rounded-md border border-[var(--color-border)] bg-[var(--color-surface)] px-3 py-2 text-sm transition hover:bg-[var(--color-surface-2)]" href={url} target="_blank" rel="noopener noreferrer" download>
    <FileDown size={15} />
    {attachment.caption || "Download"}
  </a>
{/if}
