// A technical or status question (a cause, a state, a size, progress) is answered only from a source read in the same turn.
// The desk memory, its summaries and the desk's own earlier replies are old notes: never a source for such a claim (issue 1596).
// shortcut: two word lists, so an unlisted wording gets the prompt rule only and a loose match costs one fleet_status call; upgrade to the front desk's status intent (front.ts) when the session classes its own turns.
const ASKS = /\?|^\s*(?:is|are|was|were|did|does|do|has|have|can|will)\b|\b(?:why|what|how|which|where|when|status|update|progress|brief|recap|summary)\b/i;
const TOPIC = /\b(?:status|progress|update|happened|done|finish(?:ed)?|ready|still|stuck|blocked|queued?|running|down|crash\w*|fail\w*|broke\w*|errors?|cause|reason|disk|space|node|pods?|k3s|kube\w*|cluster|gpu|cpu|ram|memory|server|container|deploy\w*|build|workers?|mates?|bug|decommission\w*)\b/i;

// The tools that read a fresh source. A question that needs more than they hold goes to the owning mate with delegate_task.
const FRESH_TOOLS = ["fleet_status", "mate_replies"];

export const freshQuestion = (texts: readonly string[]) => texts.some((text) => ASKS.test(text) && TOPIC.test(text));

// The refusal for a reply to `texts`, or undefined; `succeeded` holds the tools that succeeded so far in this turn.
export function staleAnswer(texts: readonly string[], succeeded: ReadonlySet<string>): string | undefined {
  if (!freshQuestion(texts) || FRESH_TOOLS.some((tool) => succeeded.has(tool))) return;
  return "refused: this is a technical or status question, and the chat, its summaries and your earlier replies are old notes, never a source. Call fleet_status or mate_replies first and answer only from what it returns. If it does not hold the answer, call delegate_task for the mate that owns it, or firstmate: the bridge tells the owner that you asked, and the answer follows when the mate reports";
}

// The date the old notes run through, or undefined when the burst is no technical or status question; `from` is the first message of the burst.
export const notesThrough = (texts: readonly string[], msgs: readonly { date: string }[], from: number) =>
  freshQuestion(texts) ? msgs[from - 1]?.date.slice(0, 10) ?? "an unknown date" : undefined;

export const oldNotes = (through: string) => `Old notes (source: desk memory summaries, written through ${through}). No line in them is a source for a cause, a state or progress.`;

export const FRESH_NOTICE = "This is a technical or status question. Everything earlier in this chat is old notes, your own replies too. Read fleet_status or mate_replies now and answer only from it, or call delegate_task to ask. Reply is refused until you read one.";
