/* global document, window, URL */
(() => {
  const script = document.currentScript;
  const key = script?.dataset.apurisKey ?? script?.dataset.relayKey;
  const identity = script?.dataset.apurisIdentity ?? script?.dataset.relayIdentity;
  if (!script || !key) return;
  const portal = new URL(script.src).origin;
  const frame = document.createElement("iframe");
  frame.title = "Support assistant";
  frame.src = `${portal}/widget/frame?key=${encodeURIComponent(key)}`;
  frame.hidden = true;
  Object.assign(frame.style, {
    border: "0",
    width: "min(96vw, 440px)",
    height: "min(78vh, 680px)",
    background: "white",
    borderRadius: "16px",
    boxShadow: "0 6px 30px #0003",
  });
  const root = document.createElement("div");
  Object.assign(root.style, {
    position: "fixed",
    bottom: "16px",
    right: "16px",
    display: "grid",
    justifyItems: "end",
    gap: "8px",
    zIndex: "2147483647",
  });
  const toggle = document.createElement("button");
  toggle.type = "button";
  toggle.textContent = "Chat with support";
  toggle.setAttribute("aria-expanded", "false");
  toggle.addEventListener("click", () => {
    frame.hidden = !frame.hidden;
    toggle.setAttribute("aria-expanded", String(!frame.hidden));
  });
  let initialized = false;
  window.addEventListener("message", (event) => {
    if (
      event.origin !== portal ||
      event.source !== frame.contentWindow ||
      !["apuris-widget:ready", "relay-widget:ready"].includes(event.data?.type) ||
      initialized
    )
      return;
    initialized = true;
    frame.contentWindow.postMessage(
      {
        type: event.data.type === "relay-widget:ready" ? "relay-widget:init" : "apuris-widget:init",
        identity,
      },
      portal,
    );
  });
  root.append(frame, toggle);
  const mount = () => document.body.append(root);
  if (document.body) mount();
  else document.addEventListener("DOMContentLoaded", mount, { once: true });
})();
