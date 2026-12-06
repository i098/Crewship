// A question about a cause, a state or progress is answered only from a source read in the same turn (issue 1596).
// The desk reads each owner text by its meaning (the `reading` tool, desk-actions.ts), so no word list decides what a question is.
// The desk memory, its summaries and the desk's own earlier replies are old notes: never a source for such a claim.

// The part of a reading (desk-actions.ts `Reading`) that the gate needs; a local type keeps this file free of an import cycle with desk-actions.ts.
type Read = { kind: string; topic?: string };

// The tools that read a fresh source. A question that needs more than they hold goes to the owning mate with delegate_task.
export const FRESH_TOOLS = ["fleet_status", "mate_replies"];

// The refusal for a reply when a reading of this turn is a technical or status question, or undefined; `succeeded` holds the tools that succeeded so far in this turn.
export function staleAnswer(readings: readonly Read[], succeeded: ReadonlySet<string>): string | undefined {
  const asked = readings.some((r) => r.kind === "question" && (r.topic === "technical" || r.topic === "status"));
  if (!asked || FRESH_TOOLS.some((tool) => succeeded.has(tool))) return;
  return "refused: this is a technical or status question, and the chat, its summaries and your earlier replies are old notes, never a source. Call fleet_status or mate_replies first and answer only from what it returns. If it does not hold the answer, call delegate_task for the mate that owns it, or firstmate: the bridge tells the owner that you asked, and the answer follows when the mate reports";
}

// A repository fact (a noun of a repository with a count or an "only"/"no" claim in one sentence) is texted only after a fresh read in the same turn, or as not proven.
// shortcut: a noun and claim-word match, so an unlisted wording slips through; upgrade to a reading kind for facts. The desk's own omp read is not tracked by the bridge, so only the fresh tools count.
const REPO_NOUN = /\b(?:repo(?:sitory)?|kit|branch|commits?|files?|rows?|modules?|scripts?|configs?)\b/i;
const REPO_CLAIM = /\b(?:only|no|none|zero|exactly|every|never|\d+)\b/i;
const NOT_PROVEN = /\bnot (?:proven|verified)\b/i;

// The refusal for a text that states a repository fact with no fresh read in this turn, or undefined.
export function unreadFact(text: string, succeeded: ReadonlySet<string>): string | undefined {
  if (FRESH_TOOLS.some((tool) => succeeded.has(tool)) || NOT_PROVEN.test(text)) return;
  const fact = text.split(/(?<=[.!?])\s+|\n/).find((sentence) => REPO_NOUN.test(sentence) && REPO_CLAIM.test(sentence));
  if (fact) return `refused: "${fact.trim().slice(0, 80)}" states a repository fact with no read in this turn. Call fleet_status or mate_replies first, or say the fact is not proven.`;
}

// A deadline is texted only with a date that a fresh source of this turn holds, or as not known (issue 1631: an old note said "dec 13", the charter said "dec 10").
// `fresh` is the text the fresh tools returned in this turn. shortcut: a sentence with a deadline word and a month-day or ISO date; a weekday or a relative day slips through, upgrade to a reading kind for dates.
const MONTH = "(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\\.?";
const DEADLINE_WORD = /\b(?:deadlines?|cut-?offs?|due|closes?|closing|expires?|last day)\b/i;
const DATE = new RegExp(`\\b${MONTH}\\s+\\d{1,2}\\b|\\b\\d{1,2}\\s+${MONTH}|\\b\\d{4}-\\d{2}-\\d{2}\\b|\\b\\d{1,2}/\\d{1,2}\\b`, "gi");
const NOT_KNOWN = /\b(?:not (?:proven|verified|sure)|(?:do not|don't|dont) know|unknown)\b/i;

// The refusal for a text that states a deadline no fresh source of this turn holds, or undefined.
export function unreadDeadline(text: string, fresh: string): string | undefined {
  if (NOT_KNOWN.test(text)) return;
  const seen = fresh.toLowerCase().replace(/\s+/g, " ");
  for (const sentence of text.split(/(?<=[.!?])\s+|\n/)) {
    if (DEADLINE_WORD.test(sentence) && sentence.match(DATE)?.some((date) => !seen.includes(date.toLowerCase().replace(/\s+/g, " ")))) {
      return `refused: "${sentence.trim().slice(0, 80)}" states a deadline that no source of this turn holds; the chat, its summaries and your earlier replies are old notes. Call fleet_status or mate_replies and use only a date it returns, or say you do not know the deadline.`;
    }
  }
}

// The line that marks the memory view as old notes, with the dates it covers; `end` is the first message the view leaves out.
export function oldNotes(msgs: readonly { date: string }[], end: number): string {
  const [from, to] = [msgs[0]?.date, msgs[end - 1]?.date].map((date) => date?.slice(0, 10));
  const span = !from || !to ? "an unknown date" : from === to ? from : `${from} to ${to}`;
  return `Old notes (source: desk memory summaries, dated ${span}). No line in them is a source for a cause, a state, progress or a deadline.`;
}
