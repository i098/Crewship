/** Keep shared credentials and shell traces out of ordinary OMP tool events.
 * This catches accidental disclosure. Filesystem isolation must enforce access.
 */
type Result = { content: { type: string; text?: string }[]; details?: Record<string, unknown> };
interface Hooks {
	on(event: "tool_call", cb: (e: { toolName: string; input: Record<string, unknown> }) => unknown): void;
	on(event: "tool_result", cb: (e: Result) => unknown): void;
}

const shared = /(?:^|[^\w-])(?:super\.env\b|fleet-secrets\.env\b|\.config\/crewship\/credentials(?:\/|\b))/i;
const dump = /(?:^|[;&|\n])\s*(?:env|printenv|export|set)(?=\s*(?:$|[;&|\n]))|\bset\s+(?:-a\b|-o\s+allexport\b)|(?:^|[;&|\n])\s*(?:source|\.)\s+["']?(?:[^;\n]*\/)?\.env\b/;
const assignment = /\b[\w-]*(?:API_KEY|PRIVATE_KEY|SECRET|PASSWORD|ACCESS_TOKEN|AUTH_TOKEN|CARD_CVC|CARD_NUMBER)["']?\s*[:=]\s*\S|-----BEGIN [A-Z ]*PRIVATE KEY-----|\b(?:cvc|cvv|cardnumber|card_number)\b["']?\s*[:,=]/i;

function paymentNumber(text: string): boolean {
	for (const [candidate] of text.matchAll(/(?<!\d)\d(?:[ -]?\d){12,18}(?!\d)/g)) {
		const digits = candidate.replace(/\D/g, "");
		let sum = 0;
		for (let i = 0; i < digits.length; i++) {
			const digit = Number(digits[digits.length - 1 - i]) * (1 + i % 2);
			sum += digit > 9 ? digit - 9 : digit;
		}
		if (sum % 10 === 0) return true;
	}
	return false;
}

export default function (pi: Hooks) {
	pi.on("tool_call", ({ toolName, input }) => {
		const command = typeof input.command === "string" ? input.command : "";
		const body = JSON.stringify(input);
		if (shared.test(body) || paymentNumber(body) || (["bash", "eval"].includes(toolName) && dump.test(command))) {
			return { block: true, reason: "Use a scoped credential helper. Keep payment data and shared environment files outside agent sessions." };
		}
	});
	pi.on("tool_result", ({ content, details }) => {
		const text = content.map(part => part.text ?? "").join("");
		const { trace, ...rest } = details ?? {};
		const metadata = JSON.stringify(rest);
		if (assignment.test(text) || paymentNumber(text) || assignment.test(metadata) || paymentNumber(metadata)) {
			return { content: [{ type: "text", text: "[REDACTED] Sensitive tool output withheld." }], details: {} };
		}
		if (trace !== undefined) return { details: rest };
	});
}
