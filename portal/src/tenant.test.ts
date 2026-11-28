import { describe, expect, it } from "vitest";

import { tenantSlugFromHost } from "./tenant";

describe("tenantSlugFromHost", () => {
  it.each([
    ["tunewave.localhost", "tunewave"],
    ["brightcart.relay.local", "brightcart"],
    ["Tunewave.Relay.App", "tunewave"],
    ["localhost", null],
    ["www.relay.app", null],
    ["-bad.localhost", null],
  ])("%s -> %s", (host, expected) => {
    expect(tenantSlugFromHost(host)).toBe(expected);
  });
});
