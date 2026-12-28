<script lang="ts">
  import { onDestroy, onMount } from "svelte";
  import { Check, Copy, ExternalLink, Loader2, LogIn, LogOut, UserRound, X } from "lucide-svelte";

  import type { CodexAccount, StartSignInResponse } from "../../gen/codex/v1/codex_pb";
  import { codexClient } from "../../shared/lib/clients";
  import { accountLine, sidecarTitle } from "./codexAccounts";

  const POLL_MS = 3_000;
  // Codex keeps a device code valid for about 15 minutes.
  const WAIT_MS = 15 * 60_000;

  const SIGN_IN_PENDING = "pending";
  const SIGN_IN_SUCCEEDED = "succeeded";

  type Pending = { sidecar: string; login: StartSignInResponse };

  let accounts = $state<CodexAccount[]>([]);
  let pending = $state<Pending | null>(null);
  let busy = $state(false);
  let copied = $state(false);
  let error = $state("");
  let notice = $state("");
  let poll: ReturnType<typeof setInterval> | null = null;
  let giveUp: ReturnType<typeof setTimeout> | null = null;

  function messageOf(exc: unknown): string {
    return exc instanceof Error ? exc.message : "Request failed";
  }

  async function load() {
    try {
      accounts = (await codexClient.listAccounts({})).accounts;
    } catch (exc) {
      error = messageOf(exc);
    }
  }

  function stopWaiting() {
    if (poll) clearInterval(poll);
    if (giveUp) clearTimeout(giveUp);
    poll = null;
    giveUp = null;
    pending = null;
    copied = false;
  }

  async function signIn(sidecar: string) {
    busy = true;
    error = "";
    notice = "";
    try {
      const login = await codexClient.startSignIn({ sidecar });
      stopWaiting();
      pending = { sidecar, login };
      poll = setInterval(() => void check(), POLL_MS);
      giveUp = setTimeout(() => {
        stopWaiting();
        error = "The code expired. Start again to get a new one.";
      }, WAIT_MS);
    } catch (exc) {
      error = messageOf(exc);
    } finally {
      busy = false;
    }
  }

  // The server watches the sign-in itself; the panel only asks how it went.
  async function check() {
    const waiting = pending;
    if (!waiting) return;
    try {
      const { status } = await codexClient.getSignIn({ loginId: waiting.login.loginId });
      if (status === SIGN_IN_PENDING) return;
      stopWaiting();
      await load();
      const now = accounts.find((account) => account.sidecar === waiting.sidecar);
      if (status === SIGN_IN_SUCCEEDED && now) {
        notice = `${sidecarTitle(now.sidecar)} is signed in as ${accountLine(now)}.`;
      } else {
        error = "The sign-in did not complete. Start again to get a new code.";
      }
    } catch (exc) {
      error = messageOf(exc);
    }
  }

  async function cancel() {
    const waiting = pending;
    stopWaiting();
    if (!waiting) return;
    try {
      await codexClient.cancelSignIn({ sidecar: waiting.sidecar, loginId: waiting.login.loginId });
    } catch (exc) {
      error = messageOf(exc);
    }
  }

  async function signOut(account: CodexAccount) {
    const warning =
      account.sidecar === "admin"
        ? "Sign the admin Codex out? It stops answering until someone signs it in again."
        : "Sign the guest Codex out? Guests get no answers until it is signed in again.";
    if (!confirm(warning)) return;
    busy = true;
    error = "";
    notice = "";
    try {
      const after = await codexClient.signOut({ sidecar: account.sidecar });
      accounts = accounts.map((one) => (one.sidecar === after.sidecar ? after : one));
      notice = `${sidecarTitle(account.sidecar)} is signed out.`;
    } catch (exc) {
      error = messageOf(exc);
    } finally {
      busy = false;
    }
  }

  async function copyCode(code: string) {
    await navigator.clipboard.writeText(code);
    copied = true;
  }

  onMount(() => void load());
  onDestroy(stopWaiting);
</script>

<h2>Codex accounts</h2>
<p class="hint">The ChatGPT accounts Codex works under. Signing in uses a one-time code you confirm in any browser.</p>
{#if error}<p class="error" role="alert">{error}</p>{/if}
{#if notice}<p class="notice" role="status">{notice}</p>{/if}

<ul class="accounts">
  {#each accounts as account (account.sidecar)}
    <li>
      <div class="who">
        <span class={["avatar", { off: !account.signedIn }]}><UserRound size={16} /></span>
        <div class="min-w-0">
          <p class="title">{sidecarTitle(account.sidecar)}</p>
          <p class={["line", { bad: !account.reachable }]}>{accountLine(account)}</p>
        </div>
      </div>
      <div class="buttons">
        {#if account.signedIn}
          <button type="button" disabled={busy || pending !== null} onclick={() => signOut(account)}><LogOut size={15} />Sign out</button>
        {/if}
        <button type="button" class={{ primary: !account.signedIn }} disabled={busy || pending !== null || !account.reachable} onclick={() => signIn(account.sidecar)}>
          <LogIn size={15} />{account.signedIn ? "Switch account" : "Sign in"}
        </button>
      </div>

      {#if pending?.sidecar === account.sidecar}
        <div class="device">
          <p>1. Open the sign-in page and log in to ChatGPT.</p>
          <a class="open" href={pending.login.verificationUrl} target="_blank" rel="noopener noreferrer">
            <ExternalLink size={15} />Open sign-in page
          </a>
          <p>2. Enter this code:</p>
          <button type="button" class="code" title="Copy the code" onclick={() => pending && copyCode(pending.login.userCode)}>
            {pending.login.userCode}
            {#if copied}<Check size={16} />{:else}<Copy size={16} />{/if}
          </button>
          <p class="waiting"><Loader2 size={14} class="animate-spin" />Waiting for you to confirm…</p>
          <button type="button" class="cancel" onclick={cancel}><X size={15} />Cancel</button>
        </div>
      {/if}
    </li>
  {/each}
</ul>

<style>
  h2 { margin: 0 0 8px; font-size: 12px; font-weight: 500; color: var(--color-text-muted); text-transform: uppercase; letter-spacing: 0.04em; }
  .hint { font-size: 13px; color: var(--color-text-muted); }
  .error, .notice { margin: 12px 0; font-size: 13px; }
  .error { color: var(--color-danger); }
  .notice { color: var(--color-accent); }
  .accounts { display: flex; flex-direction: column; margin-top: 10px; border: 1px solid var(--color-border); border-radius: 8px; }
  .accounts > li { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 12px; padding: 10px 12px; }
  .accounts > li + li { border-top: 1px solid var(--color-border); }
  .who { display: flex; align-items: center; gap: 10px; min-width: 0; }
  .avatar { display: grid; place-items: center; width: 32px; height: 32px; flex-shrink: 0; border-radius: 999px; color: var(--color-accent); background: var(--color-accent-soft); }
  .avatar.off { color: var(--color-text-muted); background: transparent; border: 1px dashed var(--color-border); }
  .title { font-size: 13px; font-weight: 500; }
  .line { font-size: 12px; color: var(--color-text-muted); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .line.bad { color: var(--color-danger); }
  .buttons { display: flex; gap: 8px; }
  button, .open { display: inline-flex; align-items: center; justify-content: center; gap: 7px; min-height: 34px; padding: 6px 10px; border-radius: 6px; font-size: 13px; border: 1px solid var(--color-border); }
  button:hover:not(:disabled), .open:hover { background: var(--color-accent-soft); }
  button:disabled { opacity: 0.5; cursor: default; }
  .primary { background: var(--color-accent-soft); color: var(--color-accent); border-color: transparent; }
  .device { display: flex; flex-direction: column; align-items: flex-start; gap: 8px; width: 100%; margin-top: 4px; padding: 14px; border-radius: 8px; background: var(--color-surface); border: 1px solid var(--color-border); font-size: 13px; }
  .open { color: var(--color-accent); text-decoration: none; }
  .code { gap: 10px; padding: 8px 14px; font-family: ui-monospace, monospace; font-size: 20px; font-weight: 600; letter-spacing: 0.12em; }
  .waiting { display: inline-flex; align-items: center; gap: 7px; color: var(--color-text-muted); }
  .cancel { align-self: flex-end; }
</style>
