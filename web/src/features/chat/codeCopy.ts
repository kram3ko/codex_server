const COPIED_LABEL = "Copied";
const COPIED_MS = 1500;

// One listener per message: the markup is re-rendered while a reply streams,
// so buttons inside it cannot hold handlers of their own.
export function codeCopy(node: HTMLElement) {
  async function onclick(event: MouseEvent) {
    const button = (event.target as Element).closest<HTMLButtonElement>("button.code-copy");
    const code = button?.closest(".code-block")?.querySelector("pre");
    if (!button || !code) return;
    await navigator.clipboard.writeText(code.textContent ?? "");
    const label = button.textContent;
    button.textContent = COPIED_LABEL;
    setTimeout(() => (button.textContent = label), COPIED_MS);
  }
  node.addEventListener("click", onclick);
  return () => node.removeEventListener("click", onclick);
}
