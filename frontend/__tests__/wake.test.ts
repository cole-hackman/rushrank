import { describe, expect, it } from "vitest";
import { waitForBackend } from "@/lib/wake";

function fakeIo(answers: Array<"ok" | "bad" | "throw">) {
  let clock = 0;
  let calls = 0;
  return {
    calls: () => calls,
    io: {
      fetch: async () => {
        const answer = answers[Math.min(calls, answers.length - 1)];
        calls += 1;
        if (answer === "throw") throw new TypeError("Failed to fetch");
        return { ok: answer === "ok" };
      },
      now: () => clock,
      sleep: async (ms: number) => {
        clock += ms;
      },
    },
  };
}

describe("waitForBackend", () => {
  it("returns at once when the backend is awake", async () => {
    const f = fakeIo(["ok"]);
    expect(await waitForBackend("http://api/health", 60000, f.io)).toBe(true);
    expect(f.calls()).toBe(1);
  });

  it("keeps asking through refused connections and 502s until it answers", async () => {
    const f = fakeIo(["throw", "bad", "ok"]);
    expect(await waitForBackend("http://api/health", 60000, f.io)).toBe(true);
    expect(f.calls()).toBe(3);
  });

  it("gives up after the time allowed", async () => {
    const f = fakeIo(["throw"]);
    expect(await waitForBackend("http://api/health", 9000, f.io)).toBe(false);
    expect(f.calls()).toBe(3);
  });

  it("stops asking once the caller has gone away", async () => {
    const f = fakeIo(["throw"]);
    const leaving = new AbortController();
    const sleep = f.io.sleep;
    f.io.sleep = async (ms: number) => {
      leaving.abort();
      await sleep(ms);
    };

    expect(await waitForBackend("http://api/health", 60000, f.io, leaving.signal)).toBe(false);
    expect(f.calls()).toBe(1);
  });
});
