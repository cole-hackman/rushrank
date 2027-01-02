import { afterEach, describe, expect, it, vi } from "vitest";

vi.mock("@/lib/auth", () => ({ getAccessToken: async () => "token" }));
import { fitWithin, photoError, uploadPnmPhoto } from "@/lib/photo";

afterEach(() => vi.unstubAllGlobals());

const answer = (status: number, body: unknown) =>
  vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify(body), { status })));

describe("photo upload", () => {
  it("fits the long side and never enlarges", () => {
    expect(fitWithin(4000, 3000)).toEqual({ width: 1600, height: 1200 });
    expect(fitWithin(3000, 4000)).toEqual({ width: 1200, height: 1600 });
    expect(fitWithin(400, 300)).toEqual({ width: 400, height: 300 });
  });

  it("returns the saved address", async () => {
    answer(200, { photo_url: "https://store.test/a.jpg" });
    expect(await uploadPnmPhoto("p1", new File(["x"], "a.jpg"))).toBe("https://store.test/a.jpg");
  });

  it("says what was wrong with the photo, and hides server internals", async () => {
    answer(400, { detail: "That file is not a photo we can read." });
    await expect(uploadPnmPhoto("p1", new File(["x"], "a.jpg"))).rejects.toThrow("not a photo we can read");
    expect(photoError(500, "Supabase not configured")).toBe("The photo could not be stored. Try again.");
    expect(photoError(422, [{ msg: "x" }])).toBe("The photo could not be stored. Try again.");
  });

  it("never reports success when the server could not be reached", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => { throw new TypeError("Failed to fetch"); }));
    await expect(uploadPnmPhoto("p1", new File(["x"], "a.jpg"))).rejects.toThrow("did not reach the server");
  });
});
