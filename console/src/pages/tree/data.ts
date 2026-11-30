import { unwrap, type Schemas } from "@apuris/api-client";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api } from "../../api";

export type Version = Schemas["VersionOut"];
export type VersionDetail = Schemas["VersionDetail"];
export type TreeNode = Schemas["NodeOut"];
export type Job = Schemas["JobOut"];
export type Problem = Schemas["ProblemOut"];
export type SampleTicket = Schemas["SampleTicket"];
export type Priority = NonNullable<TreeNode["default_priority"]>;

export const PRIORITIES: Priority[] = ["P1", "P2", "P3", "P4"];

export const treeKeys = {
  versions: ["issue-tree", "versions"] as const,
  version: (id: string) => ["issue-tree", "version", id] as const,
  validation: (id: string) => ["issue-tree", "validation", id] as const,
  samples: (id: string) => ["issue-tree", "samples", id] as const,
  activeJob: ["issue-tree", "active-job"] as const,
};

export function useVersions() {
  return useQuery({
    queryKey: treeKeys.versions,
    queryFn: async () => unwrap(await api.GET("/api/v1/issue-trees")).items,
  });
}

export function useVersion(id: string | null) {
  return useQuery({
    queryKey: treeKeys.version(id ?? ""),
    enabled: Boolean(id),
    queryFn: async () =>
      unwrap(
        await api.GET("/api/v1/issue-trees/{version_id}", {
          params: { path: { version_id: id ?? "" } },
        }),
      ),
  });
}

export function useValidation(id: string | null, enabled: boolean) {
  return useQuery({
    queryKey: treeKeys.validation(id ?? ""),
    enabled: Boolean(id) && enabled,
    queryFn: async () =>
      unwrap(
        await api.GET("/api/v1/issue-trees/{version_id}/validation", {
          params: { path: { version_id: id ?? "" } },
        }),
      ),
  });
}

/** The running generation job (polled every second while one runs). */
export function useActiveJob() {
  return useQuery({
    queryKey: treeKeys.activeJob,
    queryFn: async () => unwrap(await api.GET("/api/v1/issue-trees/jobs/active")) ?? null,
    refetchInterval: (query) => (query.state.data ? 1000 : false),
  });
}

export function useJob(id: string | null) {
  return useQuery({
    queryKey: ["issue-tree", "job", id],
    enabled: Boolean(id),
    queryFn: async () =>
      unwrap(
        await api.GET("/api/v1/issue-trees/jobs/{job_id}", {
          params: { path: { job_id: id ?? "" } },
        }),
      ),
    refetchInterval: (query) => {
      const status = query.state.data?.status;
      return status === "queued" || status === "running" ? 1000 : false;
    },
  });
}

export function useSamples(nodeId: string | null) {
  return useQuery({
    queryKey: treeKeys.samples(nodeId ?? ""),
    enabled: Boolean(nodeId),
    queryFn: async () =>
      unwrap(
        await api.GET("/api/v1/issue-nodes/{node_id}/sample-tickets", {
          params: { path: { node_id: nodeId ?? "" }, query: { limit: 10 } },
        }),
      ).items,
  });
}

/** Refreshes the version (and its validation) after any edit. */
export function useTreeRefresh(versionId: string) {
  const queryClient = useQueryClient();
  return () =>
    Promise.all([
      queryClient.invalidateQueries({ queryKey: treeKeys.version(versionId) }),
      queryClient.invalidateQueries({ queryKey: treeKeys.validation(versionId) }),
      queryClient.invalidateQueries({ queryKey: ["issue-tree", "samples"] }),
    ]);
}

export function useNodeUpdate(versionId: string) {
  const refresh = useTreeRefresh(versionId);
  return useMutation({
    mutationFn: async ({ id, body }: { id: string; body: Schemas["NodeUpdate"] }) =>
      unwrap(
        await api.PATCH("/api/v1/issue-nodes/{node_id}", {
          params: { path: { node_id: id } },
          body,
        }),
      ),
    onSuccess: () => refresh(),
  });
}

export function useNodeMove(versionId: string) {
  const refresh = useTreeRefresh(versionId);
  return useMutation({
    mutationFn: async ({
      id,
      parentId,
      position,
    }: {
      id: string;
      parentId: string | null;
      position: number | null;
    }) =>
      unwrap(
        await api.POST("/api/v1/issue-nodes/{node_id}/move", {
          params: { path: { node_id: id } },
          body: { parent_id: parentId, position },
        }),
      ),
    onSuccess: () => refresh(),
  });
}

// --- Tree helpers -------------------------------------------------------------------------

export function childrenOf(nodes: TreeNode[], parentId: string | null): TreeNode[] {
  return nodes
    .filter((n) => (n.parent_id ?? null) === parentId)
    .sort((a, b) => a.sort_order - b.sort_order);
}

export function sourceLabel(source: TreeNode["source"]): {
  label: string;
  tone: "accent" | "warn" | "good";
} {
  if (source === "generated") return { label: "Generated", tone: "accent" };
  if (source === "edited") return { label: "Edited", tone: "warn" };
  return { label: "New", tone: "good" };
}

export const LEVEL_NAMES = { 1: "category", 2: "group", 3: "issue" } as Record<number, string>;
