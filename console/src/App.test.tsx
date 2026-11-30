import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { session } from "./api";
import { AUTH, ME, mockApi, signedIn, signedOut } from "./test/mockApi";
import { renderApp } from "./test/render";

afterEach(() => {
  vi.unstubAllGlobals();
  session.setAccessToken(null);
  localStorage.clear();
});

describe("routing and auth", () => {
  it("sends signed-out visitors to the login page", async () => {
    mockApi(signedOut);
    renderApp("/team");
    expect(
      await screen.findByRole("heading", { level: 1, name: "Sign in to Apuris" }),
    ).toBeInTheDocument();
  });

  it("restores a session from the refresh cookie", async () => {
    mockApi(signedIn);
    renderApp("/");
    expect(await screen.findByRole("heading", { name: "Company overview" })).toBeInTheDocument();
    expect(screen.getByRole("navigation", { name: "Main" })).toBeInTheDocument();
    for (const name of ["Dashboard", "Onboarding", "Team", "Settings"]) {
      expect(screen.getByRole("link", { name })).toBeInTheDocument();
    }
  });

  it("renders a not-found page", async () => {
    mockApi(signedOut);
    renderApp("/does-not-exist");
    expect(screen.getByRole("heading", { name: "Page not found" })).toBeInTheDocument();
  });
});

describe("login", () => {
  it("validates the form before calling the API", async () => {
    const calls = mockApi(signedOut);
    renderApp("/login");
    await userEvent.click(await screen.findByRole("button", { name: "Sign in" }));
    expect(await screen.findByText("Enter your workspace name.")).toBeInTheDocument();
    expect(screen.getByText("Enter a valid email address.")).toBeInTheDocument();
    expect(calls.some((c) => c.path === "/api/v1/auth/login")).toBe(false);
  });

  it("shows the API's error message", async () => {
    mockApi({
      ...signedOut,
      "POST /api/v1/auth/login": () => ({
        status: 401,
        body: {
          error: {
            code: "invalid_credentials",
            message: "The workspace, email or password is incorrect.",
            details: {},
          },
        },
      }),
    });
    renderApp("/login");
    await userEvent.type(await screen.findByLabelText("Workspace"), "tunewave");
    await userEvent.type(screen.getByLabelText("Work email"), "owner@tunewave.test");
    await userEvent.type(screen.getByLabelText("Password"), "wrong");
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("incorrect");
  });

  it("signs in and remembers the workspace", async () => {
    const calls = mockApi({ ...signedOut, "POST /api/v1/auth/login": () => ({ body: AUTH }) });
    renderApp("/login");
    await userEvent.type(await screen.findByLabelText("Workspace"), "tunewave");
    await userEvent.type(screen.getByLabelText("Work email"), "owner@tunewave.test");
    await userEvent.type(screen.getByLabelText("Password"), "Passw0rd!");
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }));
    expect(await screen.findByRole("heading", { name: "Company overview" })).toBeInTheDocument();
    expect(calls.find((c) => c.path === "/api/v1/auth/login")?.body).toEqual({
      workspace: "tunewave",
      email: "owner@tunewave.test",
      password: "Passw0rd!",
    });
    expect(localStorage.getItem("apuris.workspace")).toBe("tunewave");
    expect(session.getAccessToken()).toBe("access-1");
  });
});

describe("signup", () => {
  it("suggests a workspace name and shows a taken slug on its field", async () => {
    mockApi({
      ...signedOut,
      "POST /api/v1/auth/signup": () => ({
        status: 409,
        body: {
          error: { code: "slug_taken", message: "That workspace name is taken.", details: {} },
        },
      }),
    });
    renderApp("/signup");
    await userEvent.type(await screen.findByLabelText("Company name"), "Acme Music Co");
    expect(screen.getByLabelText("Workspace name")).toHaveValue("acme-music-co");
    await userEvent.type(screen.getByLabelText("Your name"), "Ada");
    await userEvent.type(screen.getByLabelText("Work email"), "ada@acme.test");
    await userEvent.type(screen.getByLabelText("Password"), "Passw0rd!");
    await userEvent.click(screen.getByRole("button", { name: "Create workspace" }));
    expect(await screen.findByText("That workspace name is taken.")).toBeInTheDocument();
    expect(screen.getByLabelText("Workspace name")).toHaveAttribute("aria-invalid", "true");
  });
});

describe("password reset", () => {
  it("confirms the email without revealing whether the account exists", async () => {
    mockApi({
      ...signedOut,
      "POST /api/v1/auth/password/forgot": () => ({ status: 202, body: { status: "accepted" } }),
    });
    renderApp("/forgot-password");
    await userEvent.type(await screen.findByLabelText("Workspace"), "tunewave");
    await userEvent.type(screen.getByLabelText("Work email"), "x@y.test");
    await userEvent.click(screen.getByRole("button", { name: "Email me a reset link" }));
    expect(await screen.findByText(/If an account exists for x@y.test/)).toBeInTheDocument();
  });

  it("checks the two passwords match", async () => {
    mockApi(signedOut);
    renderApp("/reset-password?token=abcdefghijkl");
    await userEvent.type(await screen.findByLabelText("New password"), "Passw0rd!");
    await userEvent.type(screen.getByLabelText("Confirm new password"), "Passw0rd?");
    await userEvent.click(screen.getByRole("button", { name: "Change password" }));
    expect(await screen.findByText("The passwords don't match.")).toBeInTheDocument();
  });
});

describe("accept invitation", () => {
  it("shows who the invitation is for and joins", async () => {
    mockApi({
      ...signedOut,
      "GET /api/v1/auth/invitations/tok-123": () => ({
        body: {
          email: "nia@tunewave.test",
          role: "agent",
          tenant_name: "Tunewave",
          workspace: "tunewave",
          expires_at: "2030-01-01T00:00:00Z",
        },
      }),
      "POST /api/v1/auth/invitations/accept": () => ({ status: 201, body: AUTH }),
    });
    renderApp("/accept-invite?token=tok-123");
    expect(
      await screen.findByRole("heading", { name: "Join Tunewave on Apuris" }),
    ).toBeInTheDocument();
    await userEvent.type(screen.getByLabelText("Your name"), "Nia");
    await userEvent.type(screen.getByLabelText("Choose a password"), "Passw0rd!");
    await userEvent.click(screen.getByRole("button", { name: "Join workspace" }));
    await waitFor(() => expect(session.getAccessToken()).toBe("access-1"));
  });

  it("explains an invalid invitation", async () => {
    mockApi({
      ...signedOut,
      "GET /api/v1/auth/invitations/bad-token": () => ({
        status: 400,
        body: {
          error: {
            code: "invitation_invalid",
            message: "This invitation link is invalid.",
            details: {},
          },
        },
      }),
    });
    renderApp("/accept-invite?token=bad-token");
    expect(await screen.findByText("This invitation link is invalid.")).toBeInTheDocument();
  });
});

describe("team", () => {
  const members = {
    items: [
      {
        id: "u1",
        email: ME.user.email,
        full_name: ME.user.full_name,
        role: "owner",
        is_active: true,
        last_login_at: null,
        created_at: "2026-01-01T00:00:00Z",
      },
      {
        id: "u2",
        email: "nia@tunewave.test",
        full_name: "Nia Agent",
        role: "agent",
        is_active: true,
        last_login_at: null,
        created_at: "2026-01-02T00:00:00Z",
      },
    ],
  };

  it("lets owners invite and change roles", async () => {
    const calls = mockApi({
      ...signedIn,
      "GET /api/v1/team/members": () => ({ body: members }),
      "GET /api/v1/team/invitations": () => ({ body: { items: [] } }),
      "POST /api/v1/team/invitations": () => ({
        status: 201,
        body: {
          id: "i1",
          email: "new@tunewave.test",
          role: "viewer",
          expires_at: "2030-01-01T00:00:00Z",
          created_at: "2026-01-01T00:00:00Z",
        },
      }),
      "PATCH /api/v1/team/members/u2": () => ({ body: { ...members.items[1], role: "admin" } }),
    });
    renderApp("/team");
    expect(await screen.findByText("Nia Agent")).toBeInTheDocument();
    // You can't change your own role.
    expect(screen.queryByLabelText(`Role for ${ME.user.full_name}`)).not.toBeInTheDocument();
    await userEvent.selectOptions(screen.getByLabelText("Role for Nia Agent"), "admin");
    await waitFor(() => expect(calls.some((c) => c.method === "PATCH")).toBe(true));

    await userEvent.type(screen.getByLabelText("Email"), "new@tunewave.test");
    await userEvent.selectOptions(screen.getByLabelText("Role"), "viewer");
    await userEvent.click(screen.getByRole("button", { name: "Send invitation" }));
    expect(await screen.findByText("Invitation sent to new@tunewave.test")).toBeInTheDocument();
  });

  it("hides management controls from viewers", async () => {
    mockApi({
      "POST /api/v1/auth/refresh": signedIn["POST /api/v1/auth/refresh"],
      "GET /api/v1/auth/me": () => ({
        body: {
          ...ME,
          roles: ["viewer"],
          permissions: ["onboarding:read", "team:read", "tenant:read"],
        },
      }),
      "GET /api/v1/team/members": () => ({ body: members }),
      "GET /api/v1/team/invitations": () => ({ body: { items: [] } }),
    });
    renderApp("/team");
    expect(await screen.findByText("Nia Agent")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Send invitation" })).not.toBeInTheDocument();
    expect(screen.queryByLabelText("Role for Nia Agent")).not.toBeInTheDocument();
  });
});
