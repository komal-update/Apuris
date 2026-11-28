import { describe, expect, it } from "vitest";

import { childrenOf, sourceLabel, type TreeNode } from "./data";

function node(id: string, parent: string | null, order: number, depth = parent ? 2 : 1): TreeNode {
  return {
    id,
    version_id: "v",
    parent_id: parent,
    depth,
    title: id,
    slug: id,
    description: "",
    icon: null,
    sort_order: order,
    default_department_id: null,
    default_priority: null,
    is_active: true,
    source: "generated",
    ticket_count: 0,
    keywords: [],
    department_purity: null,
    steps: [],
    needs_review: false,
  };
}

describe("tree helpers", () => {
  it("lists children in sort order", () => {
    const nodes = [node("b", null, 1), node("a", null, 0), node("c", "a", 0)];
    expect(childrenOf(nodes, null).map((n) => n.id)).toEqual(["a", "b"]);
    expect(childrenOf(nodes, "a").map((n) => n.id)).toEqual(["c"]);
    expect(childrenOf(nodes, "c")).toEqual([]);
  });

  it("labels node sources", () => {
    expect(sourceLabel("generated").label).toBe("Generated");
    expect(sourceLabel("edited").label).toBe("Edited");
    expect(sourceLabel("manual").label).toBe("New");
  });
});
