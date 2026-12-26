// Shared helpers: elements, requests, dialogs, Markdown.

export const state = { user: null, aiReady: false };

/** Create an element. Text is always inserted as text, never as HTML. */
export function el(tag, props = {}, ...children) {
  const [name, ...classes] = tag.split(".");
  const node = document.createElement(name || "div");
  if (classes.length) node.className = classes.join(" ");
  for (const [key, value] of Object.entries(props)) {
    if (value === undefined || value === null || value === false) continue;
    if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else if (key in node && !key.startsWith("aria") && key !== "list") node[key] = value;
    else node.setAttribute(key, value === true ? "" : value);
  }
  node.append(...children.flat().filter((child) => child !== null && child !== undefined && child !== false));
  return node;
}

export function icon(name) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("class", "icon");
  svg.setAttribute("aria-hidden", "true");
  const use = document.createElementNS("http://www.w3.org/2000/svg", "use");
  use.setAttribute("href", `/static/icons.svg#${name}`);
  svg.append(use);
  return svg;
}

export function iconButton(name, label, onclick, extra = {}) {
  return el("button.icon-button", { type: "button", title: label, "aria-label": label, onclick, ...extra }, icon(name));
}

export class ApiError extends Error {
  constructor(message, status) {
    super(message);
    this.status = status;
  }
}

export async function request(path, { method = "GET", body, signal } = {}) {
  const isFile = body instanceof FormData;
  let response;
  try {
    response = await fetch(`/api${path}`, {
      method,
      signal,
      headers: body && !isFile ? { "Content-Type": "application/json" } : {},
      body: isFile ? body : body && JSON.stringify(body),
    });
  } catch (error) {
    if (error.name === "AbortError") throw error;
    throw new ApiError("The server could not be reached. Check that StudBot is still running.", 0);
  }
  if (!response.ok) {
    const problem = await response.json().catch(() => ({}));
    if (response.status === 401 && state.user) {
      state.user = null;
      location.reload();
    }
    throw new ApiError(problem.detail || "Something went wrong. Please try again.", response.status);
  }
  return response;
}

export async function api(path, method = "GET", body) {
  const response = await request(path, { method, body });
  return response.status === 204 ? null : response.json();
}

export function toast(message, kind = "info") {
  const node = el(`div.toast.${kind}`, {}, message);
  document.getElementById("toasts").append(node);
  setTimeout(() => node.remove(), kind === "error" ? 7000 : 2500);
}

/** Run an action from a button: block double clicks and show any error. */
export async function run(button, action) {
  if (button?.disabled) return;
  if (button) {
    button.disabled = true;
    button.classList.add("busy");
  }
  try {
    return await action();
  } catch (error) {
    if (error.name !== "AbortError") toast(error.message, "error");
  } finally {
    if (button) {
      button.disabled = false;
      button.classList.remove("busy");
    }
  }
}

export function field(label, input, hint) {
  return el("label.field", {}, el("span", {}, label), input, hint && el("small", {}, hint));
}

export function select(options, value, props = {}) {
  const node = el("select", props, options.map(([id, label]) => el("option", { value: id }, label)));
  node.value = value;
  return node;
}

/** Open a dialog with a form. onSubmit gets the form values; an error keeps the dialog open. */
export function formDialog(title, fields, submitLabel, onSubmit, danger = false) {
  const submit = el(`button.button${danger ? ".danger" : ".primary"}`, { type: "submit" }, submitLabel);
  const dialog = el("dialog", { "aria-label": title });
  const form = el(
    "form",
    {
      onsubmit: (event) => {
        event.preventDefault();
        const values = Object.fromEntries(new FormData(form));
        run(submit, async () => {
          await onSubmit(values);
          dialog.close();
        });
      },
    },
    el("h2", {}, title),
    fields,
    el("div.actions", {}, el("button.button", { type: "button", onclick: () => dialog.close() }, "Cancel"), submit),
  );
  dialog.append(form);
  dialog.addEventListener("close", () => dialog.remove());
  document.body.append(dialog);
  dialog.showModal();
  return dialog;
}

export function confirmDialog(title, text, label, action) {
  return formDialog(title, el("p", {}, text), label, action, true);
}

export function empty(title, text, ...actions) {
  return el("div.empty", {}, el("h2", {}, title), el("p", {}, text), el("div.actions", {}, actions));
}

export function pageHead(title, text, ...actions) {
  return el("header.page-head", {}, el("div", {}, el("h1", {}, title), text && el("p", {}, text)),
    el("div.actions", {}, actions));
}

export function shortDate(value) {
  const date = new Date(value.length === 10 ? `${value}T00:00` : value);
  return date.toLocaleDateString(undefined, { day: "numeric", month: "short" });
}

/** Today in the student's own time zone, as YYYY-MM-DD. */
export function today(offset = 0) {
  const date = new Date();
  date.setDate(date.getDate() + offset);
  return new Intl.DateTimeFormat("en-CA", { timeZone: state.user?.timezone }).format(date);
}

export function download(name, text, type) {
  const link = el("a", { href: URL.createObjectURL(new Blob([text], { type })), download: name });
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 1000);
}

// ------------------------------------------------------------------ Markdown

const mathToken = (name, level, pattern, hint, display) => ({
  name,
  level,
  start: (source) => source.match(hint)?.index,
  tokenizer(source) {
    const match = pattern.exec(source);
    if (match) return { type: name, raw: match[0], tex: (match[1] ?? match[2]).trim() };
  },
  renderer: (token) => {
    const holder = el("span", { "data-tex": token.tex, "data-display": display ? "1" : "0" });
    return display && level === "block" ? `<p>${holder.outerHTML}</p>` : holder.outerHTML;
  },
});

let ready = false;
function prepareMarkdown() {
  if (ready) return;
  ready = true;
  marked.use({
    gfm: true,
    breaks: true,
    extensions: [
      mathToken("blockMath", "block", /^(?:\$\$([\s\S]+?)\$\$|\\\[([\s\S]+?)\\\])\s*(?:\n|$)/, /\$\$|\\\[/, true),
      mathToken("displayMath", "inline", /^(?:\$\$([\s\S]+?)\$\$|\\\[([\s\S]+?)\\\])/, /\$\$|\\\[/, true),
      // A dollar sign followed by a space or closed before a digit is money, not mathematics.
      mathToken("inlineMath", "inline", /^(?:\$(?![\s$])((?:\\.|[^$\n\\])*?[^\s\\$])\$(?!\d)|\\\(([\s\S]+?)\\\))/, /\$|\\\(/, false),
    ],
  });
  DOMPurify.addHook("afterSanitizeAttributes", (node) => {
    if (node.tagName === "A") {
      node.setAttribute("target", "_blank");
      node.setAttribute("rel", "noopener noreferrer");
    }
  });
}

/** Turn Markdown from the AI into safe HTML inside `node`. */
export function renderMarkdown(node, text, finished = true) {
  prepareMarkdown();
  node.classList.add("markdown");
  node.innerHTML = DOMPurify.sanitize(marked.parse(text), {
    FORBID_TAGS: ["style", "form", "input", "button", "textarea", "select", "img", "video", "audio", "svg"],
    FORBID_ATTR: ["style", "id"],
  });
  for (const math of node.querySelectorAll("[data-tex]")) {
    katex.render(math.dataset.tex, math, { displayMode: math.dataset.display === "1", throwOnError: false });
  }
  for (const table of node.querySelectorAll("table")) {
    const wrapper = el("div.table-scroll");
    table.replaceWith(wrapper);
    wrapper.append(table);
  }
  if (!finished) return node;
  for (const code of node.querySelectorAll("pre code")) {
    const language = code.className.match(/language-([\w+#-]+)/)?.[1];
    const source = code.textContent;
    if (language && hljs.getLanguage(language)) hljs.highlightElement(code);
    code.parentElement.prepend(
      el("div.code-bar", {}, language || "code",
        el("button", { type: "button", onclick: () => copy(source) }, "Copy")),
    );
  }
  return node;
}

export async function copy(text) {
  try {
    await navigator.clipboard.writeText(text);
    toast("Copied");
  } catch {
    toast("The browser did not allow copying.", "error");
  }
}

// ----------------------------------------------------------- making study material

/** Fields shared by quizzes and flashcards: a topic and an optional document. */
export async function subjectFields(preset = {}) {
  if (preset.source_text) return [el("p.muted", {}, "Made from the selected answer.")];
  const documents = await api("/documents");
  return [
    field("Topic", el("input", { name: "topic", maxLength: 300, placeholder: "For example: photosynthesis" }),
      documents.length ? "Optional when you choose a document." : null),
    documents.length > 0 &&
      field("Document", select([["", "None"], ...documents.map((d) => [d.id, d.name])], preset.document_id || "",
        { name: "document_id" })),
  ];
}

export function subjectValues(values, preset = {}) {
  return {
    topic: values.topic || "",
    document_id: values.document_id ? Number(values.document_id) : null,
    source_text: (preset.source_text || "").slice(0, 12000),
  };
}

export async function quizDialog(preset = {}) {
  formDialog("New quiz", [
    ...(await subjectFields(preset)),
    el("div.row", {},
      field("Questions", el("input", { name: "count", type: "number", min: 3, max: 20, value: 8, required: true })),
      field("Difficulty", select([["easy", "Easy"], ["medium", "Medium"], ["hard", "Hard"]], "medium", { name: "difficulty" }))),
  ], "Create quiz", async (values) => {
    const quiz = await api("/quizzes", "POST",
      { ...subjectValues(values, preset), count: Number(values.count), difficulty: values.difficulty });
    location.hash = `#/quizzes/${quiz.id}`;
  });
}

export async function deckDialog(preset = {}) {
  formDialog("Make flashcards", [
    ...(await subjectFields(preset)),
    field("Cards", el("input", { name: "count", type: "number", min: 3, max: 30, value: 12, required: true })),
  ], "Create cards", async (values) => {
    const deck = await api("/decks/generate", "POST", { ...subjectValues(values, preset), count: Number(values.count) });
    location.hash = `#/cards/${deck.id}`;
  });
}
