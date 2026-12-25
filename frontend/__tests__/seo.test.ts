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
