import { readFileSync } from "node:fs";
import path from "node:path";
import { describe, expect, it } from "vitest";
import robots from "@/app/robots";
import sitemap from "@/app/sitemap";
import { SITE_URL } from "@/lib/site";

describe("sitemap", () => {
	it("lists only the landing and signup pages", () => {
		expect(sitemap().map((entry) => entry.url)).toEqual([
			`${SITE_URL}/`,
			`${SITE_URL}/get-started`,
		]);
	});
});

describe("robots", () => {
	const { rules, sitemap: sitemapUrl } = robots();
	const disallowed = [rules].flat().flatMap((rule) => rule.disallow ?? []);

	it("keeps crawlers out of the demo sign-in", () => {
		expect(disallowed).toContain("/demo");
	});

	it("leaves noindex pages crawlable", () => {
		for (const path of ["/login", "/intake", "/interest"]) {
			expect(disallowed.some((prefix) => path.startsWith(prefix))).toBe(false);
		}
	});

	it("names the sitemap", () => {
		expect(sitemapUrl).toBe(`${SITE_URL}/sitemap.xml`);
	});
});

// The layouts cannot be imported here (they pull in CSS and fonts), so these
// read the source, as the font and theme tests do.
describe("indexing defaults", () => {
	const source = (file: string) =>
		readFileSync(path.resolve(__dirname, "..", file), "utf8");

	it("keeps every route out of search unless it opts in", () => {
		expect(source("app/layout.tsx")).toMatch(/robots:\s*\{\s*index:\s*false,\s*follow:\s*false\s*\}/);
	});

	it("opts in the marketing pages and nothing else", () => {
		expect(source("app/(marketing)/layout.tsx")).toMatch(
			/robots:\s*\{\s*index:\s*true,\s*follow:\s*true\s*\}/,
		);
		for (const file of [
			"app/login/layout.tsx",
			"app/demo/layout.tsx",
			"app/intake/layout.tsx",
			"app/interest/layout.tsx",
			"app/(dashboard)/layout.tsx",
		]) {
			expect(source(file), file).not.toMatch(/index:\s*true/);
		}
	});

	it("gives each public page its own canonical", () => {
		expect(source("app/(marketing)/page.tsx")).toMatch(/canonical:\s*"\/"/);
		expect(source("app/(marketing)/get-started/page.tsx")).toMatch(/canonical:\s*"\/get-started"/);
		expect(source("app/layout.tsx")).not.toMatch(/canonical/);
	});

	// These links are shared with ?chapter=... and are useless without it.
	it("does not pin a share URL on the chapter forms", () => {
		for (const file of ["app/intake/layout.tsx", "app/interest/layout.tsx"]) {
			expect(source(file), file).not.toMatch(/\burl:/);
		}
	});
});
