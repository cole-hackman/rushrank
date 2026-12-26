import { describe, it, expect } from "vitest";
import { readFileSync, readdirSync } from "node:fs";
import path from "node:path";
import config from "../tailwind.config";

// next/font registers each family under a generated name, reachable only
// through its CSS variable. A literal family name in a utility matches nothing
// and the browser draws its default serif instead.
const root = path.resolve(__dirname, "..");
const layout = readFileSync(path.join(root, "app/layout.tsx"), "utf8");
const provided = [...layout.matchAll(/variable:\s*"(--[\w-]+)"/g)].map((m) => `var(${m[1]})`);
const generic = ["serif", "sans-serif", "monospace", "system-ui", "ui-sans-serif", "ui-serif", "ui-monospace"];

const families = Object.entries(
  config.theme.extend.fontFamily as Record<string, string | string[]>
);

describe("font utilities", () => {
  it("finds the next/font variables in the layout", () => {
    expect(provided).toContain("var(--font-sans)");
  });

  it.each(families)("font-%s uses a family that gets loaded", (_name, value) => {
    const first = (Array.isArray(value) ? value[0] : value.split(",")[0]).trim();
    expect([...provided, ...generic]).toContain(first);
  });

  it("no class names a family directly", () => {
    const offenders = ["app", "components", "lib", "providers", "ui"].flatMap((dir) =>
      (readdirSync(path.join(root, dir), { recursive: true }) as string[])
        .filter((file) => file.endsWith(".tsx") || file.endsWith(".ts"))
        .filter((file) => /font-\[['"]/.test(readFileSync(path.join(root, dir, file), "utf8")))
        .map((file) => path.join(dir, file))
    );
    expect(offenders).toEqual([]);
    // Reads every source file from disk. On a busy machine that has gone past
    // the default five seconds, so it gets a limit that fits what it does.
  }, 30_000);
});
