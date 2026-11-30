import { describe, expect, it } from "vitest";

import { tenantSlugFromHost } from "./tenant";

describe("tenantSlugFromHost", () => {
  it.each([
    ["tunewave.localhost", "tunewave"],
    ["brightcart.apuris.local", "brightcart"],
    ["Tunewave.Apuris.App", "tunewave"],
    ["localhost", null],
    ["www.apuris.app", null],
    ["-bad.localhost", null],
  ])("%s -> %s", (host, expected) => {
    expect(tenantSlugFromHost(host)).toBe(expected);
  });
});
