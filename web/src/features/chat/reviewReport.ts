// Codex writes a finished review as a summary, then one block per finding:
// "- [P1] Title — /path/file.py:7-9" followed by indented explanation lines.

export type ReviewFinding = {
  priority: number;
  title: string;
  location: string;
  body: string;
};

export type ReviewReport = {
  summary: string;
  findings: ReviewFinding[];
};

const FINDINGS_HEADING = "Full review comments:";
const FINDING_LINE = /^- \[P(\d)\] (.+?) — (\S.*)$/;
const BODY_INDENT = /^ {2}/;
export const REVIEW_META_KEY = "review";

export function isReviewRequest(meta: unknown): boolean {
  return typeof meta === "object" && meta !== null && REVIEW_META_KEY in meta;
}

/** Null when the text is not a review with findings; it is then shown as written. */
export function parseReview(text: string): ReviewReport | null {
  const at = text.indexOf(FINDINGS_HEADING);
  if (at < 0) return null;
  const findings: ReviewFinding[] = [];
  let current: ReviewFinding | null = null;
  for (const line of text.slice(at + FINDINGS_HEADING.length).split("\n")) {
    const head = FINDING_LINE.exec(line);
    if (head) {
      current = { priority: Number(head[1]), title: head[2] ?? "", location: head[3] ?? "", body: "" };
      findings.push(current);
    } else if (current && (BODY_INDENT.test(line) || !line.trim())) {
      current.body += `${line.replace(BODY_INDENT, "")}\n`;
    }
  }
  if (!findings.length) return null;
  for (const finding of findings) finding.body = finding.body.trim();
  return { summary: text.slice(0, at).trim(), findings };
}
