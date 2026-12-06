import { expect, spyOn, test } from "bun:test";
import { capView, SUBAGENT_VIEW_MAX } from "./subagent.ts";

// 327 lines of 99 bytes join to 32,699 bytes; the last line grows the view to exactly `total` bytes.
const view = (total: number) => {
  const lines = Array.from({ length: 327 }, (_, i) => String(i).padStart(99, "0"));
  return [...lines, "z".repeat(total - 32_699 - 1)].join("\n");
};

test("a view at the cap is sent whole, and one byte more drops the oldest line and logs one line", () => {
  const log = spyOn(console, "error").mockImplementation(() => {});
  try {
    const exact = view(SUBAGENT_VIEW_MAX);
    expect(Buffer.byteLength(exact)).toBe(SUBAGENT_VIEW_MAX);
    expect(capView(exact)).toBe(exact);
    expect(log).not.toHaveBeenCalled();

    const over = view(SUBAGENT_VIEW_MAX + 1);
    const cut = capView(over);
    expect(Buffer.byteLength(cut)).toBeLessThanOrEqual(SUBAGENT_VIEW_MAX);
    expect(cut).toBe(over.split("\n").slice(1).join("\n"));
    expect(log).toHaveBeenCalledTimes(1);
    expect(String(log.mock.calls[0]![0])).toContain(`cut from ${SUBAGENT_VIEW_MAX + 1} to ${Buffer.byteLength(cut)} bytes`);
  } finally { log.mockRestore(); }
});
