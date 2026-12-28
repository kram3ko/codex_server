import type { CodexAccount } from "../../gen/codex/v1/codex_pb";

const SIDECAR_TITLES: Record<string, string> = { admin: "Admin Codex", guest: "Guest Codex" };

export function sidecarTitle(sidecar: string): string {
  return SIDECAR_TITLES[sidecar] ?? sidecar;
}

export function accountLine(account: CodexAccount): string {
  if (!account.reachable) return "Not reachable";
  if (!account.signedIn) return "Signed out";
  const who = account.email ?? (account.kind === "apiKey" ? "API key" : account.kind ?? "Signed in");
  return account.plan ? `${who} · ${account.plan}` : who;
}
