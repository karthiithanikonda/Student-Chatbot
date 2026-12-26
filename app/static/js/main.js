// Sign-in, navigation and the page frame.

import { api, confirmDialog, el, field, formDialog, icon, iconButton, run, state, toast } from "./core.js";
import { chatView } from "./chat.js";
import { homeView } from "./home.js";
import { cardsView, deckView, documentsView, notesView, plannerView, quizView, quizzesView } from "./study.js";
import { adminView, settingsView } from "./settings.js";

const app = document.getElementById("app");
const PAGES = [
  ["home", "Home", "house", homeView],
  ["chat", "Chat", "message-square", chatView],
  ["documents", "Documents", "file-text", documentsView],
  ["quizzes", "Quizzes", "list-checks", quizzesView, quizView],
  ["cards", "Flashcards", "layers", cardsView, deckView],
  ["planner", "Planner", "calendar-days", plannerView],
  ["notes", "Notes", "notebook-pen", notesView],
  ["settings", "Settings", "settings", settingsView],
  ["admin", "Admin", "shield", adminView],
];

let main, sidebar, history, cleanUp;

function logo() {
  return el("a.brand", { href: "#/home" }, el("img", { src: "/static/logo.svg", alt: "", width: 32, height: 32 }), "StudBot");
}

function signInPage(status, mode = status.first_user ? "signup" : "signin") {
  const signup = mode === "signup";
  const submit = el("button.button.primary", { type: "submit" }, signup ? "Create account" : "Sign in");
  const form = el("form", {
    onsubmit: (event) => {
      event.preventDefault();
      const values = Object.fromEntries(new FormData(form));
      if (signup) values.timezone = Intl.DateTimeFormat().resolvedOptions().timeZone;
      run(submit, async () => {
        state.user = await api(signup ? "/signup" : "/signin", "POST", values);
        await start();
      });
    },
  },
  el("h1", {}, signup ? "Create your account" : "Welcome back"),
  status.first_user && signup && el("p.notice", {}, "The first account becomes the administrator of this StudBot."),
  signup && field("Name", el("input", { name: "name", required: true, maxLength: 80, autocomplete: "name" })),
  field("Email", el("input", { name: "email", type: "email", required: true, autocomplete: "email" })),
  field("Password", el("input", { name: "password", type: "password", required: true, minLength: signup ? 8 : 1,
    autocomplete: signup ? "new-password" : "current-password" }), signup && "At least 8 characters."),
  submit,
  status.signup_open || signup
    ? el("p.switch", {}, signup ? "Already have an account? " : "New here? ",
        el("button.link", { type: "button", onclick: () => signInPage(status, signup ? "signin" : "signup") },
          signup ? "Sign in" : "Create an account"))
    : el("p.switch", {}, "New accounts are created by your administrator."));

  app.className = "auth";
  app.replaceChildren(
    el("section.auth-side", {}, logo(),
      el("h2", {}, "Study with a tutor who has read your notes."),
      el("ul", {},
        el("li", {}, "Ask anything, step by step, in your own language"),
        el("li", {}, "Get answers from your own PDFs, with page numbers"),
        el("li", {}, "Practise with quizzes, flashcards and a study plan"))),
    el("main.auth-form", {}, form));
  form.querySelector("input").focus();
}

export function setMenu(open) {
  document.body.classList.toggle("menu-open", open);
}

function buildFrame() {
  app.className = "frame";
  history = el("nav.history", { "aria-label": "Earlier chats" });
  const search = el("input", {
    type: "search", placeholder: "Search chats", "aria-label": "Search chats",
    oninput: () => {
      clearTimeout(search.timer);
      search.timer = setTimeout(() => refreshHistory(search.value), 250);
    },
  });
  sidebar = el("aside.sidebar", {},
    el("div.sidebar-top", {}, logo(), iconButton("x", "Close menu", () => setMenu(false), { className: "icon-button only-small" })),
    el("a.button.accent", { href: "#/chat" }, icon("plus"), "New chat"),
    el("nav.pages", { "aria-label": "Pages" },
      PAGES.filter(([id]) => id !== "admin" || state.user.is_admin).map(([id, label, symbol]) =>
        el("a", { href: `#/${id}`, "data-page": id }, icon(symbol), label))),
    el("div.history-search", {}, icon("search"), search),
    history,
    el("div.account", {},
      el("span.avatar", { "aria-hidden": "true" }, state.user.name.trim()[0].toUpperCase()),
      el("span.account-name", {}, state.user.name),
      iconButton("sun", "Light or dark", toggleTheme),
      iconButton("log-out", "Sign out", async () => {
        await api("/signout", "POST");
        location.hash = "";
        location.reload();
      })));
  main = el("main", { id: "main" });
  app.replaceChildren(
    sidebar,
    el("div.backdrop", { onclick: () => setMenu(false) }),
    el("div.content", {}, el("div.topbar.only-small", {}, iconButton("menu", "Open menu", () => setMenu(true)), logo()), main));
}

function toggleTheme() {
  const theme = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
  document.documentElement.dataset.theme = theme;
  localStorage.setItem("theme", theme);
}

export function updateAccount() {
  sidebar.querySelector(".account-name").textContent = state.user.name;
  sidebar.querySelector(".avatar").textContent = state.user.name.trim()[0].toUpperCase();
}

export async function refreshHistory(query = "") {
  const chats = await api(`/conversations?q=${encodeURIComponent(query)}`);
  const open = location.hash.match(/^#\/chat\/(\d+)/)?.[1];
  history.replaceChildren(
    ...(chats.length ? [] : [el("p.muted", {}, query ? "No chats found." : "Your chats will appear here.")]),
    ...chats.map((chat) =>
      el(`div.history-item${String(chat.id) === open ? ".active" : ""}`, { "data-id": chat.id },
        el("a", { href: `#/chat/${chat.id}`, title: chat.title }, chat.pinned && icon("pin"), el("span", {}, chat.title)),
        el("div.history-tools", {},
          iconButton(chat.pinned ? "pin-off" : "pin", chat.pinned ? "Unpin" : "Pin", async () => {
            await api(`/conversations/${chat.id}`, "PATCH", { pinned: !chat.pinned });
            refreshHistory(query);
          }),
          iconButton("pencil", "Rename", () =>
            formDialog("Rename chat", field("Title", el("input", { name: "title", value: chat.title, required: true, maxLength: 120 })),
              "Save", async ({ title }) => {
                await api(`/conversations/${chat.id}`, "PATCH", { title });
                refreshHistory(query);
              })),
          iconButton("trash-2", "Delete", () =>
            confirmDialog("Delete this chat?", `"${chat.title}" will be deleted permanently.`, "Delete", async () => {
              await api(`/conversations/${chat.id}`, "DELETE");
              if (location.hash === `#/chat/${chat.id}`) location.hash = "#/chat";
              refreshHistory(query);
            }))))));
}

export function markActive() {
  const [page, id] = location.hash.slice(2).split("/");
  for (const link of sidebar.querySelectorAll("[data-page]")) {
    if (link.dataset.page === page) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  }
  for (const item of history.children) item.classList.toggle("active", page === "chat" && item.dataset.id === id);
}

let turn = 0;
async function navigate() {
  if (!state.user) return;
  setMenu(false);
  const [page, id] = location.hash.slice(2).split("/");
  const entry = PAGES.find(([name]) => name === page) || PAGES[0];
  if (entry[0] === "admin" && !state.user.is_admin) return void (location.hash = "#/home");
  const view = id && entry[4] ? entry[4] : entry[3];
  cleanUp?.();
  cleanUp = null;
  markActive();
  const mine = ++turn;
  const holder = el(`div.view.${entry[0]}-view`, {}, el("p.loading", {}, "Loading"));
  main.replaceChildren(holder);
  try {
    const content = await view(id);
    if (mine !== turn) return content.cleanUp?.();
    cleanUp = content.cleanUp;
    holder.replaceChildren(...[content.nodes || content].flat());
    document.title = `${entry[1]} - StudBot`;
    content.shown?.();
  } catch (error) {
    if (mine !== turn) return;
    holder.replaceChildren(el("div.empty", {}, el("h2", {}, error.status === 404 ? "This page was not found" : "This page could not be loaded"),
      el("p", {}, error.message), el("a.button", { href: "#/home" }, "Go to Home")));
  }
}

async function start() {
  state.aiReady = (await api("/status")).ai_ready;
  buildFrame();
  await refreshHistory();
  if (!location.hash.startsWith("#/")) window.history.replaceState(null, "", "#/home");
  await navigate();
}

window.addEventListener("hashchange", navigate);
document.addEventListener("keydown", (event) => event.key === "Escape" && setMenu(false));

try {
  const status = await api("/status");
  state.user = await api("/me").catch((error) => {
    if (error.status !== 401) throw error;
    return null;
  });
  if (state.user) await start();
  else signInPage(status);
} catch (error) {
  app.replaceChildren(el("p.loading", {}, error.message));
  toast(error.message, "error");
}
