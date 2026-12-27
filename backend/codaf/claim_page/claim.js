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

  // Who can fix it and what to do. `developer` is null outside developer mode.
  function steps(help) {
    const box = [
      el("p", {}, [el("strong", { text: "Who can fix it: " }), help.who]),
      el("ol", { class: "claim-steps" }, help.steps.map((step) => el("li", { text: step }))),
    ];
    if (help.developer) {
      box.push(
        el("p", { class: "claim-developer" }, [
          el("strong", { text: "Developer install: " }),
          help.developer,
        ]),
      );
    }
    return box;
  }

  function details(text) {
    return el("details", { class: "claim-details" }, [
      el("summary", { text: "Details for support" }),
      el("p", { text: text }),
    ]);
  }

  function fixBox(heading, children) {
    return el("section", { class: "claim-admin", "aria-labelledby": "claim-admin-h" }, [
      el("h2", { id: "claim-admin-h", text: heading }),
      ...children,
    ]);
  }

  // Used only when a reply carries no words of its own
  const NO_HELP = {
    title: "This install can't be claimed yet",
    heading: "For your workspace admin",
    problem: "Something PartyFact needs is not set up, so it stays locked.",
    who: "Someone who can manage this app in Databricks, or a workspace admin.",
    steps: ["On the app's Overview page in Databricks, select Stop, then Start."],
  };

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
              "Nobody has claimed this copy of PartyFact yet. You created it, so you can. " +
              "Claiming makes you its only owner: nobody else will be able to open it.",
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
              ? "This copy of PartyFact belongs to someone else. Only they can open it, and it " +
                "can't be handed over."
              : "Nobody has claimed this copy of PartyFact yet, and only the person who created " +
                "it can.",
          }),
          who([
            [status.owner ? "Owner" : "Created by", owner],
            ["Signed in as", you],
          ]),
          fixBox("What you can do", [
            el("ol", { class: "claim-steps" }, [
              el("li", {
                text:
                  "To get your own copy, open the PartyFact listing in Databricks Marketplace and " +
                  "install it. If you're not allowed to, ask a workspace admin for permission to " +
                  "install it yourself: whoever installs it is the only one who can claim it.",
              }),
              el("li", {
                text:
                  "If this copy is yours, you're signed in with another account. Sign in to " +
                  "Databricks with the account you installed it with, then open the app again.",
              }),
            ]),
          ]),
        ],
      });
      return;
    }
    if (status.state === "unavailable") {
      const help = status.help || NO_HELP;
      render("unavailable", {
        eyebrow: "Locked",
        title: help.title,
        children: [
          el("p", { text: help.problem }),
          el("p", { text: "Nobody can open PartyFact until this is fixed." }),
          fixBox(help.heading, [
            ...steps(help),
            details(status.reason || "No reason was given."),
          ]),
        ],
      });
      return;
    }
    const silent = !status.refused;
    render("error", {
      eyebrow: "Can't check",
      title: silent ? "PartyFact didn't answer" : "Couldn't check who you are",
      children: [
        el("p", {
          text: silent
            ? "The app may be starting, or it may have stopped."
            : "PartyFact couldn't confirm your Databricks sign-in, so it stays closed to you.",
        }),
        fixBox(
          "What to do",
          [
            ...steps(silent ? NO_ANSWER : NO_SIGN_IN),
            details(status.detail || "No reply from the app."),
          ],
        ),
      ],
    });
  }

  const NO_ANSWER = {
    who: "You, or someone who can manage this app in Databricks.",
    steps: [
      "Wait a minute, then reload this page.",
      "If it still doesn't answer, open the app's Overview page in Databricks and check that it " +
        "is running. If it has stopped, select Start. If it stops again, its log says why.",
    ],
  };
  const NO_SIGN_IN = {
    who: "You. If the steps don't help, a workspace admin.",
    steps: [
      "Reload this page. If Databricks asks you to allow PartyFact to act for you, accept.",
      "If that doesn't help, sign out of Databricks, sign in again, and open PartyFact from the " +
        "Apps page of the workspace it's installed in.",
      "Still stuck? Ask a workspace admin to open Settings > Development and check that user " +
        "authorization for apps isn't set to None.",
    ],
  };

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
      show({ ...status, state: "unavailable", reason: data.error.message, help: data.error.help });
      return;
    }
    button.disabled = false;
    button.textContent = "Claim this install";
    error.textContent =
      "PartyFact couldn't confirm the claim. Reload this page to see whether it worked, then try " +
      "again if it didn't. If it keeps failing, ask a workspace admin to check that the app's " +
      "Lakebase database is running.";
  }

  // A server error may carry anything, so it is shown only when it is a short sentence of plain
  // words: no address, path, host name, setting or token has this shape.
  function plainWords(text) {
    return (
      typeof text === "string" &&
      text.length <= 200 &&
      /^[A-Za-z][a-z']{0,19}(?:[,;:.]? (?:[A-Za-z][a-z']{0,19}|[A-Z]{2,6}|\d{1,4}))*[.]?$/.test(text)
    );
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
    if (resp.ok) return show(data);
    // A 5xx is the app failing, not a refused sign-in
    const refused = resp.status < 500 && Boolean(data.detail);
    const said = refused || plainWords(data.detail) ? `: ${data.detail}` : "";
    show({ state: "error", refused, detail: `HTTP ${resp.status}${said}` });
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", load);
  else load();
})();
