Bun.plugin({
  name: "omp-terminal-stub",
  setup(build) {
    build.module("@oh-my-pi/pi-tui/driver/session", () => ({
      loader: "object",
      exports: { writeTerminalSequence: (sequence: string) => { process.stdout.write(sequence); } },
    }));
  },
});
