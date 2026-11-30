import { unwrap, type Schemas } from "@apuris/api-client";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api } from "../../api";

export type OnboardingState = Schemas["OnboardingStateOut"];
export type Step = Schemas["OnboardingStatePatch"]["complete_step"] & string;
export type Upload = Schemas["UploadDetail"];
export type Department = Schemas["DepartmentOut"];
export type MappingTarget = Schemas["MappingRequest"]["mapping"][string];

export const STEPS: { id: Step; label: string }[] = [
  { id: "upload", label: "Upload tickets" },
  { id: "map", label: "Map columns" },
  { id: "validate", label: "Validate & import" },
  { id: "departments", label: "Departments" },
  { id: "sla", label: "SLA targets" },
];

export const stateKey = ["onboarding", "state"] as const;

export function useOnboardingState() {
  return useQuery({
    queryKey: stateKey,
    queryFn: async () => unwrap(await api.GET("/api/v1/onboarding/state")),
  });
}

/** Polls while the upload is being read or imported. */
export function useUpload(id: string | null | undefined) {
  return useQuery({
    queryKey: ["onboarding", "upload", id],
    enabled: Boolean(id),
    queryFn: async () =>
      unwrap(
        await api.GET("/api/v1/onboarding/uploads/{upload_id}", {
          params: { path: { upload_id: id ?? "" } },
        }),
      ),
    refetchInterval: (query) => {
      const status = query.state.data?.status;
      return status === "uploaded" || status === "validating" ? 1000 : false;
    },
  });
}

export function useDepartments() {
  return useQuery({
    queryKey: ["onboarding", "departments"],
    queryFn: async () => unwrap(await api.GET("/api/v1/departments")).items,
  });
}

/** PATCH the wizard state; refreshes everything that depends on it. */
export function useStateChange() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (body: Schemas["OnboardingStatePatch"]) =>
      unwrap(await api.PATCH("/api/v1/onboarding/state", { body })),
    onSuccess: (state) => {
      queryClient.setQueryData(stateKey, state);
    },
  });
}

export const TARGET_LABELS: Record<MappingTarget, string> = {
  title: "Ticket title",
  text: "Ticket text",
  department: "Department",
  priority: "Priority",
  created_at: "Created time",
  resolved_at: "Resolved time",
  channel: "Channel",
  external_id: "External ID",
  ignore: "Ignore",
};
