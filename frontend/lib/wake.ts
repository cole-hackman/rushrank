// A booting instance that just failed will fail again if asked at once.
const BOOT_PAUSE_MS = 3000;

/**
 * Wait for the backend to answer its health route.
 *
 * The backend sleeps when idle and can take most of a minute to boot. Asking
 * early starts that boot, and awaiting the result lets a caller hold back a
 * write, which is never retried, until the server is up. Resolves false when
 * nothing answered within `maxWaitMs`.
 */
export async function waitForBackend(
  healthUrl: string,
  maxWaitMs = 75000,
  io: {
    fetch: (url: string, init: { cache: "no-store"; signal: AbortSignal }) => Promise<{ ok: boolean }>;
    now: () => number;
    sleep: (ms: number) => Promise<void>;
  } = {
    fetch: (url, init) => fetch(url, init),
    now: () => Date.now(),
    sleep: (ms) => new Promise((resolve) => setTimeout(resolve, ms)),
  },
): Promise<boolean> {
  const deadline = io.now() + maxWaitMs;
  while (io.now() < deadline) {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), Math.max(1000, deadline - io.now()));
    try {
      const res = await io.fetch(healthUrl, { cache: "no-store", signal: controller.signal });
      if (res.ok) return true;
    } catch {
      // Refused, timed out, or answered by the host's "starting" page.
    } finally {
      clearTimeout(timer);
    }
    await io.sleep(BOOT_PAUSE_MS);
  }
  return false;
}
