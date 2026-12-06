// A question about a cause, a state or progress is answered only from a source read in the same turn (issue 1596).
// The desk reads each owner text by its meaning (the `reading` tool, desk-actions.ts), so no word list decides what a question is.
// The desk memory, its summaries and the desk's own earlier replies are old notes: never a source for such a claim.

// The part of a reading (desk-actions.ts `Reading`) that the gate needs; a local type keeps this file free of an import cycle with desk-actions.ts.
type Read = { kind: string; topic?: string };

// The tools that read a fresh source. A question that needs more than they hold goes to the owning mate with delegate_task.
const FRESH_TOOLS = ["fleet_status", "mate_replies"];

// The refusal for a reply when a reading of this turn is a technical or status question, or undefined; `succeeded` holds the tools that succeeded so far in this turn.
export function staleAnswer(readings: readonly Read[], succeeded: ReadonlySet<string>): string | undefined {
  const asked = readings.some((r) => r.kind === "question" && (r.topic === "technical" || r.topic === "status"));
  if (!asked || FRESH_TOOLS.some((tool) => succeeded.has(tool))) return;
  return "refused: this is a technical or status question, and the chat, its summaries and your earlier replies are old notes, never a source. Call fleet_status or mate_replies first and answer only from what it returns. If it does not hold the answer, call delegate_task for the mate that owns it, or firstmate: the bridge tells the owner that you asked, and the answer follows when the mate reports";
}

// The line that marks the memory view as old notes, with the dates it covers; `end` is the first message the view leaves out.
export function oldNotes(msgs: readonly { date: string }[], end: number): string {
  const [from, to] = [msgs[0]?.date, msgs[end - 1]?.date].map((date) => date?.slice(0, 10));
  const span = !from || !to ? "an unknown date" : from === to ? from : `${from} to ${to}`;
  return `Old notes (source: desk memory summaries, dated ${span}). No line in them is a source for a cause, a state or progress.`;
}
