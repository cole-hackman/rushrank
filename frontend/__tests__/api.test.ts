import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const auth = vi.hoisted(() => ({
  getAccessToken: vi.fn(async () => "token-1" as string | null),
  refreshAccessToken: vi.fn(async () => true),
  SIGNED_OUT_EVENT: "rushrank:signed-out",
}));
vi.mock("@/lib/auth", () => auth);

import { api, BACKEND_WAKING_EVENT } from "@/lib/api";

type Reply = { status: number; body?: unknown; headers?: Record<string, string> } | Error;

/** Answers each fetch with the next reply in the list. */
function serve(...replies: Reply[]) {
  const fetchMock = vi.fn(async (_url: string, _init?: RequestInit) => {
    const reply = replies.shift();
    if (!reply) throw new Error("unexpected extra request");
    if (reply instanceof Error) throw reply;
    return new Response(reply.body === undefined ? "" : JSON.stringify(reply.body), {
      status: reply.status,
      headers: { "content-type": "application/json", ...reply.headers },
    });
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

/** What each request sent: its method and its JSON body. */
function sentRequests(fetchMock: ReturnType<typeof serve>) {
  return fetchMock.mock.calls.map(([, init]) => ({
    method: init?.method,
    body: init?.body ? JSON.parse(init.body as string) : undefined,
  }));
}

/** Runs a call to the end, through any pause it takes before retrying. */
async function settle<T>(call: Promise<T>): Promise<T | Error> {
  const outcome = call.catch((e: Error) => e);
  await vi.runAllTimersAsync();
  return outcome;
}

beforeEach(() => {
  vi.useFakeTimers();
  auth.getAccessToken.mockResolvedValue("token-1");
  auth.refreshAccessToken.mockResolvedValue(true);
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.clearAllMocks();
});

describe("api: a normal request", () => {
  it("sends the session token and returns the JSON body", async () => {
    const fetchMock = serve({ status: 200, body: { id: "p1" } });

    expect(await settle(api("/pnms/p1"))).toEqual({ id: "p1" });

    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toMatch(/\/api\/pnms\/p1$/);
    expect((init?.headers as Record<string, string>).Authorization).toBe("Bearer token-1");
    expect(sentRequests(fetchMock)).toEqual([{ method: "GET", body: undefined }]);
  });

  it("sends a write with its method and body", async () => {
    const fetchMock = serve({ status: 200, body: { id: "e1" } });

    await settle(api("/events", { method: "POST", body: { name: "Smoker" } }));

    expect(sentRequests(fetchMock)).toEqual([{ method: "POST", body: { name: "Smoker" } }]);
  });

  it("gives up on a request that never answers", async () => {
    const fetchMock = vi.fn(
      (_url: string, init?: RequestInit) =>
        new Promise<Response>((_resolve, reject) => {
          init?.signal?.addEventListener("abort", () =>
            reject(Object.assign(new Error("aborted"), { name: "AbortError" })),
          );
        }),
    );
    vi.stubGlobal("fetch", fetchMock);

    const error = (await settle(api("/events", { method: "POST", body: {} }))) as Error;

    expect(error.message).toMatch(/timed out/i);
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("shows the server's own sentence when a request is refused", async () => {
    serve({ status: 400, body: { detail: "That PNM is not part of this round" } });

    const error = (await settle(api("/votes", { method: "POST", body: {} }))) as Error;

    expect(error.message).toBe("That PNM is not part of this round");
  });
});

describe("api: a sleeping backend", () => {
  it.each([502, 503, 504])("retries a read once after a %i, after a pause", async (status) => {
    const fetchMock = serve({ status }, { status: 200, body: ["ok"] });

    const call = api("/pnms");
    // A booting server answers the same again if asked straight away.
    await vi.advanceTimersByTimeAsync(2900);
    expect(fetchMock).toHaveBeenCalledTimes(1);
    await vi.advanceTimersByTimeAsync(200);

    expect(await call).toEqual(["ok"]);
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it("tells the page it is waking the server", async () => {
    const page = new EventTarget();
    vi.stubGlobal("window", page);
    const heard = vi.fn();
    page.addEventListener(BACKEND_WAKING_EVENT, heard);
    serve({ status: 503 }, { status: 200, body: [] });

    await settle(api("/pnms"));

    expect(heard).toHaveBeenCalledTimes(1);
  });

  it("retries a read once after a refused connection", async () => {
    const fetchMock = serve(new TypeError("Failed to fetch"), { status: 200, body: ["ok"] });

    expect(await settle(api("/pnms"))).toEqual(["ok"]);
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it("gives up after the one retry", async () => {
    const fetchMock = serve({ status: 503 }, { status: 503 });

    expect(await settle(api("/pnms"))).toBeInstanceOf(Error);
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  // A write that timed out may still have landed; sending it again could
  // create a second PNM or event.
  it.each(["POST", "PATCH", "PUT", "DELETE"] as const)("never repeats a %s", async (method) => {
    const fetchMock = serve({ status: 503 });

    expect(await settle(api("/pnms", { method, body: {} }))).toBeInstanceOf(Error);
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("never repeats a write whose connection failed", async () => {
    const fetchMock = serve(new TypeError("Failed to fetch"));

    expect(await settle(api("/pnms", { method: "POST", body: {} }))).toBeInstanceOf(Error);
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });
});

describe("api: an expired session", () => {
  it("refreshes once and repeats the request", async () => {
    const fetchMock = serve({ status: 401 }, { status: 200, body: { ok: true } });

    expect(await settle(api("/me"))).toEqual({ ok: true });
    expect(auth.refreshAccessToken).toHaveBeenCalledTimes(1);
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it("repeats a write exactly as it was sent", async () => {
    const fetchMock = serve({ status: 401 }, { status: 200, body: { ok: true } });
    const vote = { round_id: "r1", pnm_id: "p1", choice: "YES" };

    await settle(api("/votes", { method: "POST", body: vote }));

    expect(sentRequests(fetchMock)).toEqual([
      { method: "POST", body: vote },
      { method: "POST", body: vote },
    ]);
  });

  it("reports the session as expired and signs the page out when the refresh fails", async () => {
    auth.refreshAccessToken.mockResolvedValue(false);
    const page = new EventTarget();
    vi.stubGlobal("window", page);
    const signedOut = vi.fn();
    page.addEventListener(auth.SIGNED_OUT_EVENT, signedOut);
    const fetchMock = serve({ status: 401 });

    const error = (await settle(api("/me"))) as Error;

    expect(error.message).toMatch(/session has expired/i);
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(signedOut).toHaveBeenCalledTimes(1);
  });

  it("does not loop when the repeated request is refused too", async () => {
    const fetchMock = serve({ status: 401 }, { status: 401 });

    const error = (await settle(api("/me"))) as Error;

    expect(error.message).toMatch(/session has expired/i);
    expect(auth.refreshAccessToken).toHaveBeenCalledTimes(1);
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });
});

describe("api: rate limiting", () => {
  it("waits as long as the server asks, then sends the same vote again", async () => {
    const fetchMock = serve(
      { status: 429, headers: { "retry-after": "2" } },
      { status: 200, body: { ok: true } },
    );
    const vote = { round_id: "r1", pnm_id: "p1", choice: "YES" };

    const call = api("/votes", { method: "POST", body: vote });
    await vi.advanceTimersByTimeAsync(1900);
    expect(fetchMock).toHaveBeenCalledTimes(1);
    await vi.advanceTimersByTimeAsync(200);

    expect(await call).toEqual({ ok: true });
    // A retry that dropped the body or the method would lose the vote.
    expect(sentRequests(fetchMock)).toEqual([
      { method: "POST", body: vote },
      { method: "POST", body: vote },
    ]);
  });

  it("never waits more than five seconds, whatever the server asks", async () => {
    const fetchMock = serve(
      { status: 429, headers: { "retry-after": "3600" } },
      { status: 200, body: { ok: true } },
    );

    const call = api("/votes", { method: "POST", body: {} });
    await vi.advanceTimersByTimeAsync(5100);

    expect(await call).toEqual({ ok: true });
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it("says the request was not recorded when it is limited twice", async () => {
    const fetchMock = serve({ status: 429 }, { status: 429 });

    const error = (await settle(api("/votes", { method: "POST", body: {} }))) as Error;

    expect(error.message).toMatch(/did not record/i);
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });
});
