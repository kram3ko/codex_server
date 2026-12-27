<script lang="ts">
  import { AlertDialog } from "bits-ui";

  let {
    open = $bindable(false),
    title,
    description,
    confirmLabel,
    onconfirm
  }: {
    open: boolean;
    title: string;
    description: string;
    confirmLabel: string;
    onconfirm: () => void;
  } = $props();
</script>

<AlertDialog.Root bind:open>
  <AlertDialog.Portal>
    <AlertDialog.Overlay class="fixed inset-0 z-50 bg-black/50" />
    <AlertDialog.Content
      class="fixed left-1/2 top-1/2 z-50 w-[min(26rem,calc(100vw-2rem))] -translate-x-1/2 -translate-y-1/2 rounded-[var(--radius-card)] border border-[var(--color-border)] bg-[var(--color-surface)] p-5 shadow-[var(--shadow-popover)]"
    >
      <AlertDialog.Title class="text-base font-semibold">{title}</AlertDialog.Title>
      <AlertDialog.Description class="mt-1.5 text-sm text-[var(--color-text-muted)]">
        {description}
      </AlertDialog.Description>
      <div class="mt-5 flex justify-end gap-2">
        <AlertDialog.Cancel
          class="h-9 rounded-[var(--radius-control)] border border-[var(--color-border)] px-3.5 text-sm transition hover:bg-[var(--color-surface-2)]"
        >
          Cancel
        </AlertDialog.Cancel>
        <AlertDialog.Action
          class="h-9 rounded-[var(--radius-control)] bg-[var(--color-danger)] px-3.5 text-sm font-medium text-white transition hover:brightness-110"
          onclick={onconfirm}
        >
          {confirmLabel}
        </AlertDialog.Action>
      </div>
    </AlertDialog.Content>
  </AlertDialog.Portal>
</AlertDialog.Root>
