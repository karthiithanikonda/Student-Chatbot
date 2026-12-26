// Personal settings and administration.

import { api, confirmDialog, copy, download, el, field, formDialog, icon, iconButton, pageHead, request, run, select, state, toast } from "./core.js";
import { updateAccount } from "./main.js";

const LANGUAGES = ["English", "Telugu", "Hindi", "Tamil", "Kannada", "Malayalam", "Marathi", "Bengali", "Gujarati", "Punjabi",
  "Urdu", "Spanish", "French", "German", "Arabic"];
const password = (name, autocomplete) => el("input", { name, type: "password", required: true, minLength: autocomplete === "new-password" ? 8 : 1, autocomplete });

export async function settingsView() {
  const memories = await api("/memories");
  const user = state.user;
  const zones = Intl.supportedValuesOf?.("timeZone") || [];
  if (!zones.includes(user.timezone)) zones.unshift(user.timezone);

  const save = el("button.button.primary", { type: "submit" }, "Save");
  const profile = el("form.panel", {
    onsubmit: (event) => {
      event.preventDefault();
      run(save, async () => {
        Object.assign(user, await api("/me", "PUT", Object.fromEntries(new FormData(profile))));
        updateAccount();
        toast("Saved");
      });
    },
  }, el("h2", {}, "Profile"),
  el("div.row", {},
    field("Your name", el("input", { name: "name", required: true, maxLength: 80, value: user.name })),
    field("Name of your assistant", el("input", { name: "bot_name", required: true, maxLength: 40, value: user.bot_name }))),
  el("div.row", {},
    field("What you study", el("input", { name: "level", maxLength: 80, value: user.level, placeholder: "For example: B.Tech CSE, 2nd year" })),
    field("Answers in", select(LANGUAGES.map((name) => [name, name]), user.language, { name: "language" }))),
  field("Time zone", select(zones.map((zone) => [zone, zone]), user.timezone, { name: "timezone" })),
  save);

  const list = el("div");
  const show = () => list.replaceChildren(...(memories.length ? memories.map((memory) =>
    el("div.line", {}, el("span", {}, memory.text), iconButton("x", "Forget this", (event) => run(event.currentTarget, async () => {
      await api(`/memories/${memory.id}`, "DELETE");
      memories.splice(memories.indexOf(memory), 1);
      show();
    })))) : [el("p.muted", {}, "Nothing yet. Tell StudBot about yourself in a chat, for example \"I study B.Tech\".")]));
  show();
  const addMemory = el("button.button", { type: "submit" }, "Add");
  const memoryForm = el("form.inline", {
    onsubmit: (event) => {
      event.preventDefault();
      run(addMemory, async () => {
        memories.push(await api("/memories", "POST", Object.fromEntries(new FormData(memoryForm))));
        memoryForm.reset();
        show();
      });
    },
  }, el("input", { name: "text", required: true, maxLength: 300, placeholder: "Something StudBot should remember", "aria-label": "New memory" }), addMemory);

  return [
    pageHead("Settings"),
    profile,
    el("section.panel", {}, el("h2", {}, "What StudBot remembers about you"), list, memoryForm),
    el("section.panel", {}, el("h2", {}, "Account"), el("p.muted", {}, user.email),
      el("div.actions", {},
        el("button.button", {
          type: "button",
          onclick: () => formDialog("Change password", [
            field("Current password", password("current", "current-password")),
            field("New password", password("new", "new-password"), "At least 8 characters."),
          ], "Change", async (values) => {
            await api("/me/password", "POST", values);
            toast("Password changed. Other devices were signed out.");
          }),
        }, icon("key-round"), "Change password"),
        el("button.button", {
          type: "button",
          onclick: (event) => run(event.currentTarget, async () =>
            download("studbot-my-data.json", JSON.stringify(await api("/me/export"), null, 2), "application/json")),
        }, icon("download"), "Download my data"),
        el("button.button.danger", {
          type: "button",
          onclick: () => formDialog("Delete your account?", [
            el("p", {}, "All your chats, documents, quizzes, cards, plans and notes will be deleted permanently."),
            field("Your password", password("password", "current-password")),
          ], "Delete everything", async (values) => {
            await api("/me/delete", "POST", values);
            location.hash = "";
            location.reload();
          }, true),
        }, "Delete account"))),
  ];
}

export async function adminView() {
  const [ai, overview, users, accuracy] = await Promise.all([
    api("/admin/ai"), api("/admin/overview"), api("/admin/users"), api("/admin/accuracy"),
  ]);

  return [
    pageHead("Admin", `${overview.users} user${overview.users === 1 ? "" : "s"}, ${overview.active_users} active in the last 7 days`),
    aiPanel(ai),
    accuracyPanel(accuracy),
    el("section.panel", {}, el("h2", {}, "Use"),
      el("div.stats", {}, [
        [overview.ai_requests, "AI requests in 7 days"], [overview.conversations, "chats"], [overview.documents, "documents"],
        [overview.quizzes, "quizzes"], [`${overview.liked} / ${overview.disliked}`, "good / poor answers"],
      ].map(([value, label]) => el("div.stat", {}, el("b", {}, String(value)), el("span", {}, label))))),
    accessPanel(overview),
    usersPanel(users),
  ];
}

function aiPanel(ai) {
  const find = (id) => ai.providers.find((provider) => provider.id === id);
  const provider = select(ai.providers.map((p) => [p.id, p.label]), ai.provider || "gemini", { name: "provider", onchange: change });
  const key = el("input", { name: "api_key", type: "password", autocomplete: "off", spellcheck: false });
  const model = el("input", { name: "model", maxLength: 120, list: "models" });
  const models = el("datalist", { id: "models" });
  const address = el("input", { name: "base_url", type: "url", maxLength: 300 });
  const hint = el("small");
  const keyField = field("API key", key);
  keyField.append(hint);
  const addressField = field("Address", address);
  const help = el("p.muted");
  const result = el("p.result", { role: "status" });

  function change() {
    const chosen = find(provider.value);
    const current = ai.provider === chosen.id;
    model.value = current ? ai.model : chosen.model;
    address.value = current ? ai.base_url : chosen.base_url;
    addressField.hidden = !["ollama", "custom"].includes(chosen.id);
    keyField.hidden = chosen.id === "ollama";
    key.value = "";
    key.placeholder = current && ai.has_key ? "Saved. Leave empty to keep it." : "Paste the key here";
    hint.replaceChildren(...(chosen.key_url ? ["Get a key at ", el("a", { href: chosen.key_url, target: "_blank", rel: "noopener noreferrer" }, new URL(chosen.key_url).host + new URL(chosen.key_url).pathname)] : []));
    help.textContent = chosen.id === "ollama"
      ? `Install Ollama from ollama.com, then run: ollama pull ${chosen.model}. Everything stays on this computer.`
      : chosen.id === "gemini" ? "Has a free tier. Google may use what is sent on the free tier to improve its products." : "";
    result.textContent = "";
    models.replaceChildren();
  }
  const values = () => ({ provider: provider.value, model: model.value, base_url: address.value, api_key: key.value.trim() || null });

  const connect = el("button.button.primary", { type: "submit" }, "Test and save");
  const form = el("form.panel", {
    onsubmit: (event) => {
      event.preventDefault();
      result.textContent = "Testing";
      run(connect, async () => {
        try {
          const { reply, warning } = await api("/admin/ai", "PUT", values());
          result.textContent = reply ? `Connected. ${warning} The AI says: ${reply}` : `Saved, but the test got no answer. ${warning}`;
          Object.assign(ai, { provider: provider.value, model: model.value, base_url: address.value, has_key: ai.has_key || Boolean(key.value), ready: true });
          key.value = "";
          key.placeholder = "Saved. Leave empty to keep it.";
          state.aiReady = true;
          badge();
        } catch (error) {
          result.textContent = `Not saved. ${error.message}`;
          throw error;
        }
      });
    },
  });
  const status = el("span.badge");
  const badge = () => {
    status.textContent = ai.ready ? "Connected" : "Not connected";
    status.classList.toggle("on", ai.ready);
  };
  badge();
  change();
  form.append(
    el("h2", {}, "AI service ", status), help,
    el("div.row", {}, field("Service", provider), field("Model", model)), models, addressField, keyField,
    el("div.actions", {}, connect,
      el("button.button", {
        type: "button",
        onclick: (event) => run(event.currentTarget, async () => {
          const names = await api("/admin/ai/models", "POST", values());
          models.replaceChildren(...names.map((name) => el("option", { value: name })));
          toast(`${names.length} models found. Clear the Model box to see them.`);
        }),
      }, "Load models"),
      ai.provider && el("button.button", {
        type: "button",
        onclick: () => confirmDialog("Disconnect the AI service?", "The saved key will be deleted. Chats and study material stay.", "Disconnect", async () => {
          await api("/admin/ai", "DELETE");
          state.aiReady = false;
          window.dispatchEvent(new HashChangeEvent("hashchange"));
        }),
      }, "Disconnect")),
    result);
  return form;
}

function accuracyPanel(last) {
  const summary = el("p");
  const details = el("div");
  const bar = el("progress", { hidden: true, "aria-label": "Questions checked" });
  function show(data) {
    if (!data) return summary.replaceChildren("Not measured yet.");
    summary.replaceChildren(el("strong", {}, `${data.correct} of ${data.answered} correct (${Math.round((100 * data.correct) / Math.max(data.answered, 1))}%)`),
      ` with ${data.model}, ${new Date(data.at).toLocaleString()}.`,
      data.failed > 0 && ` ${data.failed} question${data.failed > 1 ? "s" : ""} got no answer from the AI service and are not counted.`);
    details.replaceChildren(...data.wrong.map((item) => el("div.answer", {}, el("strong", {}, item.question),
      el("p.muted", {}, `Expected: ${item.expected}. The AI said: ${item.got || "nothing readable"}`))));
  }
  show(last);
  const button = el("button.button", {
    type: "button",
    onclick: () => run(button, async () => {
      bar.hidden = false;
      bar.removeAttribute("value");
      details.replaceChildren();
      try {
        const response = await request("/admin/accuracy", { method: "POST" });
        const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
        let buffer = "";
        for (let part = await reader.read(); !part.done; part = await reader.read()) {
          const lines = (buffer + part.value).split("\n");
          buffer = lines.pop();
          for (const line of lines.filter(Boolean)) {
            const event = JSON.parse(line);
            if (event.result) {
              show(event.result);
              continue;
            }
            bar.max = event.total;
            bar.value = event.done;
            summary.textContent = `${event.done} of ${event.total} questions checked, ${event.correct} correct so far`;
          }
        }
      } finally {
        bar.hidden = true;
      }
    }),
  }, "Check accuracy");
  return el("section.panel", {}, el("h2", {}, "Accuracy"),
    el("p.muted", {}, "Asks the connected AI 60 questions with known answers from ten subjects and counts the correct ones. It uses 60 AI requests and can take several minutes."),
    summary, bar, details, el("div.actions", {}, button));
}

function accessPanel(overview) {
  const save = el("button.button.primary", { type: "submit" }, "Save");
  const open = el("input", { type: "checkbox", checked: overview.signup_open });
  const limit = el("input", { type: "number", min: 0, max: 100000, value: overview.daily_limit, required: true });
  return el("form.panel", {
    onsubmit: (event) => {
      event.preventDefault();
      run(save, async () => {
        await api("/admin/settings", "PUT", { signup_open: open.checked, daily_limit: Number(limit.value) });
        toast("Saved");
      });
    },
  }, el("h2", {}, "Access"), el("label.check", {}, open, "Anyone who can open this page may create an account"),
  field("AI requests per student in 24 hours", limit, "0 means no limit."), save);
}

function usersPanel(users) {
  const again = () => window.dispatchEvent(new HashChangeEvent("hashchange"));
  const change = (user, values) => (event) => run(event.currentTarget, async () => {
    await api(`/admin/users/${user.id}`, "PATCH", values);
    again();
  });
  return el("section.panel", {}, el("h2", {}, "Users"), ...users.map((user) => el("div.user-line", {},
    el("div.grow", {}, el("strong", {}, user.name), user.is_admin && el("span.badge.on", {}, "Admin"), !user.is_active && el("span.badge", {}, "Off"),
      el("small", {}, `${user.email} · ${user.requests} AI requests`)),
    user.id !== state.user.id && el("div.actions", {},
      el("button.chip", { type: "button", onclick: change(user, { is_active: !user.is_active }) }, user.is_active ? "Switch off" : "Switch on"),
      el("button.chip", { type: "button", onclick: change(user, { is_admin: !user.is_admin }) }, user.is_admin ? "Remove admin" : "Make admin"),
      el("button.chip", {
        type: "button",
        onclick: () => confirmDialog("Reset the password?", `${user.name} will be signed out and get a temporary password.`, "Reset", async () => {
          const { password: temporary } = await api(`/admin/users/${user.id}/reset-password`, "POST");
          formDialog("Temporary password", [el("p", {}, `Give this to ${user.name}. It is shown only once.`), el("code.secret", {}, temporary)],
            "Copy", () => copy(temporary));
        }),
      }, "Reset password")))));
}
