import { zodResolver } from "@hookform/resolvers/zod";
import { unwrap, type Schemas } from "@apuris/api-client";
import { Badge, Button, Card, Input, Select, Table, useToast } from "@apuris/ui";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useForm } from "react-hook-form";
import { z } from "zod";

import { api } from "../api";
import { useCan, useMe } from "../auth/useAuth";
import { applyApiError, errorMessage } from "../lib/forms";
import { FormError } from "./auth/AuthLayout";
import styles from "./Page.module.css";

type Member = Schemas["MemberOut"];
type Invitation = Schemas["InvitationOut"];
type RoleName = Schemas["InviteRequest"]["role"];

const ROLES: { value: RoleName; label: string }[] = [
  { value: "owner", label: "Owner" },
  { value: "admin", label: "Admin" },
  { value: "lead", label: "Team lead" },
  { value: "agent", label: "Agent" },
  { value: "viewer", label: "Viewer" },
];

const inviteSchema = z.object({
  email: z.string().trim().email("Enter a valid email address."),
  role: z.enum(["owner", "admin", "agent", "viewer"]),
});
type InviteValues = z.infer<typeof inviteSchema>;

function formatDate(value: string | null | undefined) {
  return value ? new Date(value).toLocaleString() : "Never";
}

export function TeamPage() {
  const me = useMe();
  const canWrite = useCan("team:write");
  const isOwner = me.roles.includes("owner");
  const toast = useToast();
  const queryClient = useQueryClient();

  const members = useQuery({
    queryKey: ["team", "members"],
    queryFn: async () => unwrap(await api.GET("/api/v1/team/members")).items,
  });
  const invitations = useQuery({
    queryKey: ["team", "invitations"],
    queryFn: async () => unwrap(await api.GET("/api/v1/team/invitations")).items,
  });
  const refresh = () => queryClient.invalidateQueries({ queryKey: ["team"] });
  const onError = (error: unknown) =>
    toast.push({ title: "That didn't work", description: errorMessage(error), tone: "crit" });

  const changeRole = useMutation({
    mutationFn: async ({ id, role }: { id: string; role: RoleName }) =>
      unwrap(
        await api.PATCH("/api/v1/team/members/{member_id}", {
          params: { path: { member_id: id } },
          body: { role },
        }),
      ),
    onSuccess: (member) => {
      toast.push({ title: `${member.full_name} is now ${member.role}`, tone: "good" });
      void refresh();
    },
    onError,
  });
  const setActive = useMutation({
    mutationFn: async ({ id, active }: { id: string; active: boolean }) => {
      const path = active
        ? "/api/v1/team/members/{member_id}/reactivate"
        : "/api/v1/team/members/{member_id}/deactivate";
      return unwrap(await api.POST(path, { params: { path: { member_id: id } } }));
    },
    onSuccess: (member) => {
      toast.push({
        title: `${member.full_name} ${member.is_active ? "reactivated" : "deactivated"}`,
        tone: "good",
      });
      void refresh();
    },
    onError,
  });
  const revoke = useMutation({
    mutationFn: async (id: string) =>
      unwrap(
        await api.DELETE("/api/v1/team/invitations/{invitation_id}", {
          params: { path: { invitation_id: id } },
        }),
      ),
    onSuccess: () => {
      toast.push({ title: "Invitation revoked" });
      void refresh();
    },
    onError,
  });

  const editable = (member: Member) =>
    canWrite && member.id !== me.user.id && (isOwner || member.role !== "owner");
  const roleOptions = ROLES.filter((r) => isOwner || r.value !== "owner");

  return (
    <div className={styles.page}>
      <header className={styles.header}>
        <div>
          <h1>Team</h1>
          <p>Who can use the {me.tenant.name} workspace, and what they can do.</p>
        </div>
      </header>

      {canWrite && (
        <InviteForm
          roleOptions={roleOptions}
          onInvited={(email) => {
            toast.push({ title: `Invitation sent to ${email}`, tone: "good" });
            void refresh();
          }}
        />
      )}

      <Table<Member>
        caption="Members"
        rows={members.data ?? []}
        rowKey={(m) => m.id}
        empty={members.isPending ? "Loading…" : "No members."}
        columns={[
          {
            key: "name",
            header: "Name",
            render: (m) => (
              <div>
                <div>
                  {m.full_name}
                  {m.id === me.user.id && <span className={styles.muted}> (you)</span>}
                </div>
                <div className={styles.muted}>{m.email}</div>
              </div>
            ),
          },
          {
            key: "role",
            header: "Role",
            render: (m) =>
              editable(m) ? (
                <Select
                  label={`Role for ${m.full_name}`}
                  hideLabel
                  value={m.role ?? ""}
                  options={roleOptions}
                  disabled={changeRole.isPending}
                  onChange={(e) =>
                    changeRole.mutate({ id: m.id, role: e.target.value as RoleName })
                  }
                />
              ) : (
                <Badge tone="accent">{m.role ?? "none"}</Badge>
              ),
          },
          {
            key: "status",
            header: "Status",
            render: (m) =>
              m.is_active ? (
                <Badge tone="good">Active</Badge>
              ) : (
                <Badge tone="warn">Deactivated</Badge>
              ),
          },
          { key: "last", header: "Last sign-in", render: (m) => formatDate(m.last_login_at) },
          {
            key: "actions",
            header: <span className="apuris-visually-hidden">Actions</span>,
            align: "right",
            render: (m) =>
              editable(m) ? (
                <Button
                  size="sm"
                  variant={m.is_active ? "secondary" : "ghost"}
                  onClick={() => setActive.mutate({ id: m.id, active: !m.is_active })}
                  aria-label={`${m.is_active ? "Deactivate" : "Reactivate"} ${m.full_name}`}
                >
                  {m.is_active ? "Deactivate" : "Reactivate"}
                </Button>
              ) : null,
          },
        ]}
      />

      <Table<Invitation>
        caption="Pending invitations"
        rows={invitations.data ?? []}
        rowKey={(i) => i.id}
        empty={invitations.isPending ? "Loading…" : "No pending invitations."}
        columns={[
          { key: "email", header: "Email" },
          { key: "role", header: "Role", render: (i) => <Badge>{i.role}</Badge> },
          { key: "expires", header: "Expires", render: (i) => formatDate(i.expires_at) },
          {
            key: "actions",
            header: <span className="apuris-visually-hidden">Actions</span>,
            align: "right",
            render: (i) =>
              canWrite ? (
                <Button
                  size="sm"
                  variant="ghost"
                  onClick={() => revoke.mutate(i.id)}
                  aria-label={`Revoke invitation for ${i.email}`}
                >
                  Revoke
                </Button>
              ) : null,
          },
        ]}
      />
    </div>
  );
}

function InviteForm({
  roleOptions,
  onInvited,
}: {
  roleOptions: { value: RoleName; label: string }[];
  onInvited: (email: string) => void;
}) {
  const [formError, setFormError] = useState<string | null>(null);
  const {
    register,
    handleSubmit,
    reset,
    setError,
    formState: { errors, isSubmitting },
  } = useForm<InviteValues>({
    resolver: zodResolver(inviteSchema),
    defaultValues: { email: "", role: "agent" },
  });
  const onSubmit = handleSubmit(async (values) => {
    setFormError(null);
    try {
      unwrap(await api.POST("/api/v1/team/invitations", { body: values }));
      reset({ email: "", role: values.role });
      onInvited(values.email);
    } catch (error) {
      setFormError(applyApiError(error, setError, ["email", "role"]));
    }
  });
  return (
    <Card
      title="Invite a teammate"
      description="They'll get an email with a link to set their password."
    >
      <form className={styles.form} onSubmit={onSubmit} noValidate>
        <FormError message={formError} />
        <div className={styles.inline}>
          <Input label="Email" type="email" error={errors.email?.message} {...register("email")} />
          <Select label="Role" options={roleOptions} {...register("role")} />
          <Button type="submit" loading={isSubmitting}>
            Send invitation
          </Button>
        </div>
      </form>
    </Card>
  );
}
