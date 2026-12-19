// The install claim screen (#189). Every value from the server is set with textContent.
"use strict";

(function () {
  try {
    const saved = window.localStorage.getItem("codaf-theme");
    const dark = window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches;
    document.documentElement.dataset.theme =
      saved === "light" || saved === "dark" ? saved : dark ? "dark" : "light";
  } catch (_err) {
    document.documentElement.dataset.theme = "light";
  }

  function el(tag, attrs, children) {
    const node = document.createElement(tag);
    for (const [key, value] of Object.entries(attrs || {})) {
      if (key === "text") node.textContent = value;
      else node.setAttribute(key, value);
    }
    for (const child of children || []) node.append(child);
    return node;
  }

  function who(rows) {
    const list = el("dl", { class: "claim-who" });
    for (const [label, value] of rows) {
      if (!value) continue;
      list.append(el("div", {}, [el("dt", { text: label }), el("dd", { text: value })]));
    }
    return list;
  }

  function openLink() {
    return el("a", { class: "claim-button", href: "/", text: "Open PartyFact" });
  }

  async function readJson(resp) {
    // Always read the body, even on errors (an unread reply keeps the request open)
    try {
      return await resp.json();
    } catch (_err) {
      return {};
    }
  }

  function render(state, view) {
    const main = document.getElementById("claim");
    const body = document.getElementById("claim-body");
    main.dataset.state = state;
    document.getElementById("claim-eyebrow").textContent = view.eyebrow;
    const title = document.getElementById("claim-title");
    title.textContent = view.title;
    document.title = `${view.title} · PartyFact`;
    body.replaceChildren(...view.children);
    if (view.focus) title.focus();
  }

  function show(status, extra) {
    const you = status.you || "";
    if (status.state === "claimable") {
      const button = el("button", { class: "claim-button", type: "button", text: "Claim this install" });
      const error = el("p", { class: "claim-error", role: "alert" });
      button.addEventListener("click", () => claim(status, button, error));
      render("claimable", {
        eyebrow: "Unclaimed install",
        title: "Claim this install",
        children: [
          el("p", {
            text:
              "You created this app, so you can claim it. Claiming makes you its only owner: " +
              "nobody else will be able to open it.",
          }),
          who([
            ["Created by", status.creator],
            ["Signed in as", you],
          ]),
          el("div", { class: "claim-actions" }, [
            button,
            el("p", { class: "claim-note", text: "This can't be undone from inside the app." }),
          ]),
          error,
        ],
      });
      return;
    }
    if (status.state === "yours") {
      const claimed = Boolean(extra && extra.claimed);
      render("yours", {
        eyebrow: claimed ? "Claimed" : "Your install",
        title: claimed ? "It's yours" : "This install is yours",
        focus: claimed,
        children: [
          el("p", {
            text: claimed
              ? "You own this install now. Only you can open it."
              : "You already own this install.",
          }),
          who([["Owner", status.owner || you]]),
          el("div", { class: "claim-actions" }, [openLink()]),
        ],
      });
      return;
    }
    if (status.state === "not_your_install") {
      const owner = status.owner || status.creator;
      render("not_your_install", {
        eyebrow: status.owner ? "Claimed install" : "Unclaimed install",
        title: "Not your install",
        focus: Boolean(extra && extra.refused),
        children: [
          el("p", {
            text: status.owner
              ? "This install belongs to someone else, and only they can open it."
              : "Only the person who created this app can claim it.",
          }),
          who([
            [status.owner ? "Owner" : "Created by", owner],
            ["Signed in as", you],
          ]),
          el("p", {
            class: "claim-note",
            text: "Each engineer installs their own copy. Ask your workspace admin how to get one.",
          }),
        ],
      });
      return;
    }
    if (status.state === "unavailable") {
      render("unavailable", {
        eyebrow: "Locked",
        title: "This install can't be claimed yet",
        children: [
          el("p", {
            text:
              "The app couldn't find out who created it, so it stays locked. Nobody can open " +
              "it until this is fixed.",
          }),
          el("section", { class: "claim-admin", "aria-labelledby": "claim-admin-h" }, [
            el("h2", { id: "claim-admin-h", text: "For your workspace admin" }),
            el("p", { text: status.reason || "No reason was given." }),
          ]),
        ],
      });
      return;
    }
    render("error", {
      eyebrow: "Can't check",
      title: "Couldn't check who you are",
      children: [
        el("p", {
          text:
            (status && status.detail) ||
            "The app couldn't verify your identity. Reload the page to try again.",
        }),
      ],
    });
  }

  async function claim(status, button, error) {
    button.disabled = true;
    button.textContent = "Claiming…";
    error.textContent = "";
    let resp;
    try {
      resp = await fetch("/api/install/claim", {
        method: "POST",
        credentials: "same-origin",
        headers: { "Content-Type": "application/json", "X-CoDAF-CSRF": status.csrf_token },
        body: "{}",
      });
    } catch (_err) {
      resp = null;
    }
    const data = resp ? await readJson(resp) : {};
    if (resp && resp.ok) {
      show({ ...status, state: "yours", owner: data.owner }, { claimed: true });
      return;
    }
    const code = data && data.error && data.error.code;
    if (code === "not_your_install") {
      show({ ...status, state: "not_your_install", owner: data.error.owner || null }, { refused: true });
      return;
    }
    if (code === "unavailable") {
      show({ ...status, state: "unavailable", reason: data.error.message });
      return;
    }
    button.disabled = false;
    button.textContent = "Claim this install";
    error.textContent = "The claim didn't go through. Try again.";
  }

  async function load() {
    let resp;
    try {
      resp = await fetch("/api/install/status", { credentials: "same-origin" });
    } catch (_err) {
      show({ state: "error" });
      return;
    }
    const data = await readJson(resp);
    show(resp.ok ? data : { state: "error", detail: data.detail });
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", load);
  else load();
})();
