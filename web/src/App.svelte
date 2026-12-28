<script lang="ts">
  import { LogOut, Monitor, Moon, NotebookTabs, Settings, Sun } from "lucide-svelte";

  import AdminPanel from "./features/admin/AdminPanel.svelte";
  import { auth, LAUNCH_FAILED_EVENT } from "./features/auth/auth";
  import Login from "./features/auth/Login.svelte";
  import Signup from "./features/auth/Signup.svelte";
  import Chat from "./features/chat/Chat.svelte";
  import Notes from "./features/notes/Notes.svelte";
  import { userClient } from "./shared/lib/clients";
  import { theme } from "./shared/lib/theme.svelte";

  type Route = "chat" | "notes" | "admin";
  type AuthView = "login" | "signup";

  // URL `?invite=XYZ` → одразу signup-форма з префілленим токеном.
  const inviteFromUrl = new URLSearchParams(window.location.search).get("invite") ?? "";

  let signedIn = $state(auth.signedIn);
  let route = $state<Route>("chat");
  let authView = $state<AuthView>(inviteFromUrl ? "signup" : "login");
  let isAdmin = $state(false);
  let canCall = $state(false);
  let launchError = $state("");
  let notesView: Notes | undefined = $state();

  function navigate(next: Route) {
    if (route === "notes" && !notesView?.canNavigate()) return false;
    route = next;
    return true;
  }

  async function refreshRole() {
    try {
      const me = await userClient.me({});
      isAdmin = me.role === "ADMIN";
      canCall = me.canCall;
    } catch {
      isAdmin = false;
      canCall = false;
    }
  }

  $effect(() => {
    const onLoginEvent = () => {
      signedIn = true;
      void refreshRole();
    };
    const onLogoutEvent = () => {
      signedIn = false;
      isAdmin = false;
    };
    const onLaunchFailed = (e: Event) => {
      launchError = e instanceof CustomEvent && typeof e.detail === "string" ? e.detail : "";
    };
    window.addEventListener("auth:login", onLoginEvent);
    window.addEventListener("auth:logout", onLogoutEvent);
    window.addEventListener(LAUNCH_FAILED_EVENT, onLaunchFailed);
    if (signedIn) void refreshRole();
    return () => {
      window.removeEventListener("auth:login", onLoginEvent);
      window.removeEventListener("auth:logout", onLogoutEvent);
      window.removeEventListener(LAUNCH_FAILED_EVENT, onLaunchFailed);
    };
  });

  function onLogin() {
    signedIn = true;
    route = "chat";
    if (inviteFromUrl) {
      // Чистимо `?invite=...` з URL після успішного signup, щоб f5 не подразнював.
      const url = new URL(window.location.href);
      url.searchParams.delete("invite");
      window.history.replaceState({}, "", url.toString());
    }
    void refreshRole();
  }

  function logout() {
    if (route === "notes" && !notesView?.canNavigate()) return;
    void auth.logout();
    signedIn = false;
    isAdmin = false;
    authView = "login";
  }
</script>

{#if !signedIn}
  {#if launchError}
    <p class="px-4 pt-4 text-center text-sm text-[var(--color-danger)]">Telegram sign-in: {launchError}</p>
  {/if}
  {#if authView === "signup"}
    <Signup
      onlogin={onLogin}
      onswitch={() => (authView = "login")}
      initialInvite={inviteFromUrl}
    />
  {:else}
    <Login
      onlogin={onLogin}
      onswitch={() => (authView = "signup")}
    />
  {/if}
{:else}
  <div class="min-h-screen text-[var(--color-text)]">
    {#snippet navigation(compact = false)}
      <button class={["nav-row", { compact, current: route === "notes" }]} title="Notes" type="button" onclick={() => navigate("notes")}>
        <NotebookTabs size={16} />{#if !compact}<span>Notes</span>{/if}
      </button>
      {#if isAdmin}
        <button class={["nav-row", { compact, current: route === "admin" }]} title="Settings" type="button" onclick={() => navigate("admin")}>
          <Settings size={16} />{#if !compact}<span>Settings</span>{/if}
        </button>
      {/if}
    {/snippet}

    {#snippet account(compact = false)}
      <div class="flex gap-1 p-2 {compact ? 'flex-col items-center' : 'items-center justify-end'}">
        <button class="icon-btn" type="button" title="Theme: {theme.mode} ({theme.resolved})" onclick={theme.cycle}>
          {#if theme.mode === "auto"}
            <Monitor size={16} />
          {:else if theme.mode === "light"}
            <Sun size={16} />
          {:else}
            <Moon size={16} />
          {/if}
        </button>
        <button class="icon-btn" type="button" title="Log out" onclick={logout}>
          <LogOut size={16} />
        </button>
      </div>
    {/snippet}

    {#snippet workspaceContent()}
    {#if route === "notes"}
      <Notes bind:this={notesView} />
    {:else if route === "admin" && isAdmin}
      <AdminPanel />
    {/if}
    {/snippet}
    <Chat {navigation} {account} {canCall} {isAdmin} title={route === "notes" ? "Notes" : route === "admin" ? "Settings" : undefined} content={route === "chat" ? undefined : workspaceContent} onopenchat={() => navigate("chat")} />
  </div>
{/if}
