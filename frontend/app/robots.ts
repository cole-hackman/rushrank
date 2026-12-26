import type { MetadataRoute } from "next";
import { SITE_URL } from "@/lib/site";

export default function robots(): MetadataRoute.Robots {
	return {
		rules: {
			userAgent: "*",
			allow: "/",
			// /demo signs in with a POST as soon as it loads, so it is not crawled.
			// Other private pages stay crawlable so their noindex tag is seen.
			disallow: "/demo",
		},
		sitemap: `${SITE_URL}/sitemap.xml`,
	};
}
