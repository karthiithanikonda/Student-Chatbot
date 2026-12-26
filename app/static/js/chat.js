// The chat page: streamed answers, documents, voice and actions on answers.

import {
  api, copy, deckDialog, download, el, field, formDialog, icon, iconButton, quizDialog, renderMarkdown,
  request, run, select, state, toast,
} from "./core.js";
import { markActive, refreshHistory, updateAccount } from "./main.js";

const MODES = [
  ["tutor", "Any subject", "Explains step by step"],
  ["guide", "Guide me", "Gives hints, not answers"],
  ["exam", "Exam prep", "Writes answers that score marks"],
  ["code", "Coding", "Explains and fixes code"],
  ["friend", "Friendly chat", "Just talk"],
];
const STARTERS = [
  ["tutor", "Explain Newton's three laws with everyday examples"],
  ["code", "Explain Dijkstra's algorithm and write it in Python"],
  ["guide", "Help me solve 2x² + 5x - 3 = 0, one hint at a time"],
  ["exam", "Write a 5-mark answer on the causes of the French Revolution"],
];
const SPEECH = {
  English: "en-IN", Telugu: "te-IN", Hindi: "hi-IN", Tamil: "ta-IN", Kannada: "kn-IN", Malayalam: "ml-IN",
  Marathi: "mr-IN", Bengali: "bn-IN", Gujarati: "gu-IN", Punjabi: "pa-IN", Urdu: "ur-IN", Spanish: "es-ES",
  French: "fr-FR", German: "de-DE", Arabic: "ar-SA",
};

export async function chatView(id) {
  const [chat, documents] = await Promise.all([
    id ? api(`/conversations/${id}`) : { id: null, title: "", mode: "tutor", document_ids: [], messages: [] },
    api("/documents"),
  ]);
  let chatId = chat.id;
  let controller = null;
  let recognition = null;
  let alive = true;
  const chosen = new Set(chat.document_ids.filter((docId) => documents.some((d) => d.id === docId)));

  const list = el("div.messages", { "aria-live": "off" });
  const scroller = el("div.scroller", {}, list);
  const nearEnd = () => scroller.scrollHeight - scroller.scrollTop - scroller.clientHeight < 120;
  const toEnd = () => (scroller.scrollTop = scroller.scrollHeight);

  // ------------------------------------------------------------- messages

  function sourceList(sources) {
    if (!sources?.length) return null;
    return el("details.sources", {}, el("summary", {}, `${sources.length} source${sources.length > 1 ? "s" : ""}`),
      el("ol", {}, sources.map((source, index) =>
        el("li", { value: index + 1 },
          source.url && /^https:\/\//.test(source.url)
            ? el("a", { href: source.url, target: "_blank", rel: "noopener noreferrer" }, `${source.title} (Wikipedia)`)
            : el("strong", {}, source.title + (source.page ? `, page ${source.page}` : "")),
          el("p", {}, source.text)))));
  }

  function answerTools(message, node) {
    const vote = (value, name, label) => iconButton(name, label, async (event) => {
      const next = message.feedback === value ? 0 : value;
      await run(event.currentTarget, () => api(`/messages/${message.id}/feedback`, "POST", { value: next }));
      message.feedback = next;
      for (const button of node.querySelectorAll("[data-vote]")) {
        button.setAttribute("aria-pressed", String(Number(button.dataset.vote) === next));
      }
    }, { "data-vote": value, "aria-pressed": String(message.feedback === value) });
    const isLast = list.lastElementChild === node;
    return el("div.tools", {},
      iconButton("copy", "Copy", () => copy(message.content)),
      iconButton("volume-2", "Read aloud", () => speak(message.content)),
      iconButton("bookmark-plus", "Save as note", () => saveNote(message)),
      message.id && vote(1, "thumbs-up", "Good answer"),
      message.id && vote(-1, "thumbs-down", "Poor answer"),
      isLast && iconButton("refresh-cw", "Answer again", () => send({ regenerate: true })),
      el("button.chip", { type: "button", onclick: () => quizDialog({ source_text: message.content }) }, icon("list-checks"), "Quiz me"),
      el("button.chip", { type: "button", onclick: () => deckDialog({ source_text: message.content }) }, icon("layers"), "Flashcards"));
  }

  function messageNode(message) {
    if (message.role === "user") return el("article.message.user", {},
      message.image && el("img.photo", { src: message.image, alt: "Your photo" }), el("div.bubble", {}, message.content));
    const body = el("div.body");
    const node = el("article.message.assistant", {}, el("div.who", {}, state.user.bot_name), body);
    fill(node, message);
    return node;
  }

  function fill(node, message) {
    const body = node.querySelector(".body");
    renderMarkdown(body, message.content);
    node.querySelectorAll(".sources, .tools, .stopped").forEach((old) => old.remove());
    if (message.status === "stopped") node.append(el("p.stopped", {}, "Stopped before the end."));
    if (message.status === "error") node.append(el("p.stopped", {}, "This answer was cut off by a problem."));
    const sources = sourceList(message.sources);
    if (sources) node.append(sources);
    node.message = message;
  }

  function refreshTools() {
    for (const node of list.querySelectorAll(".assistant")) {
      node.querySelector(".tools")?.remove();
      if (node.message) node.append(answerTools(node.message, node));
    }
  }

  function welcome() {
    list.replaceChildren(el("div.welcome", {},
      el("h1", {}, `What are we studying, ${state.user.name.split(" ")[0]}?`),
      !state.aiReady && el("p.notice", {}, "No AI service is connected yet, so only the calculator, document search and Wikipedia work. ",
        state.user.is_admin ? el("a", { href: "#/admin" }, "Connect one now") : "Ask your administrator to connect one."),
      el("div.starters", {}, STARTERS.map(([mode, text]) =>
        el("button", { type: "button", onclick: () => { modes.value = mode; send({ text }); } }, text)))));
  }

  function saveNote(message) {
    const heading = message.content.split("\n").find((line) => line.trim()) || "Note";
    formDialog("Save as note", field("Title", el("input", {
      name: "title", required: true, maxLength: 160, value: heading.replace(/[#*_`$>]/g, "").trim().slice(0, 80),
    })), "Save", async ({ title }) => {
      await api("/notes", "POST", { title, content: message.content });
      toast("Saved to Notes");
    });
  }

  // --------------------------------------------------------------- sending

  async function send({ text = "", regenerate = false, image = "" }) {
    if (controller || (!regenerate && !text.trim() && !image)) return;
    stopSpeaking();
    recognition?.stop();
    controller = new AbortController();
    setBusy(true);
    if (!chatId && !regenerate) list.replaceChildren();
    const previous = regenerate ? list.lastElementChild : null;
    previous?.remove();
    const question = regenerate ? null : messageNode({ role: "user", content: text.trim() || "Please explain or solve what is in this photo.", image });
    const body = el("div.body", {}, el("div.typing", { "aria-label": "Thinking" }, el("i"), el("i"), el("i")));
    const answer = el("article.message.assistant.live", {}, el("div.who", {}, state.user.bot_name), body);
    list.append(...[question, answer].filter(Boolean));
    refreshTools();
    toEnd();

    const message = { role: "assistant", content: "", sources: [], status: "stopped", feedback: 0, id: null };
    let started = false;
    let timer = null;
    const slow = setTimeout(() => body.querySelector(".typing")?.after(el("p.muted", {}, "The AI service is slow right now. Still trying.")), 8000);
    const paint = () => {
      timer = null;
      const follow = nearEnd();
      renderMarkdown(body, message.content, false);
      if (follow) toEnd();
    };

    try {
      const response = await request("/chat", {
        method: "POST",
        signal: controller.signal,
        body: {
          conversation_id: chatId, message: text, image, mode: modes.value, document_ids: [...chosen],
          look_up: lookUp.getAttribute("aria-pressed") === "true", regenerate,
        },
      });
      for await (const event of readEvents(response)) {
        if (event.type === "start") {
          started = true;
          const isNew = !chatId;
          chatId = event.conversation_id;
          Object.assign(state.user, event.profile);
          updateAccount();
          answer.querySelector(".who").textContent = state.user.bot_name;
          if (isNew && alive) window.history.replaceState(null, "", `#/chat/${chatId}`);
          refreshHistory().then(() => alive && markActive());
          if (event.learned.length) toast(`I'll remember: ${event.learned.join("; ")}`);
        } else if (event.type === "sources") message.sources = event.sources;
        else if (event.type === "notice") toast(event.message);
        else if (event.type === "delta") {
          message.content += event.text;
          timer ??= setTimeout(paint, 70);
        } else if (event.type === "done") {
          message.id = event.message_id;
          message.status = "done";
        } else if (event.type === "error") {
          message.id = event.message_id;
          message.status = "error";
          throw new Error(event.message);
        }
      }
    } catch (error) {
      if (error.name !== "AbortError") {
        toast(error.message, "error");
        if (!message.content) body.replaceChildren(el("p.failed", {}, error.message));
      }
      if (!started) {
        // The question was not saved, so give it back.
        question?.remove();
        answer.remove();
        if (previous) list.append(previous);
        if (!regenerate && !input.value) input.value = text;
        if (image) showPhoto(image);
        if (!list.children.length && !chatId) welcome();
      }
    } finally {
      clearTimeout(timer);
      clearTimeout(slow);
      controller = null;
      answer.classList.remove("live");
      const follow = nearEnd();
      if (message.content) fill(answer, message);
      else if (answer.isConnected && !answer.querySelector(".failed")) body.replaceChildren(el("p.failed", {}, "Stopped."));
      if (started && !message.content) {
        answer.append(el("div.tools", {}, el("button.chip", { type: "button", onclick: () => { answer.remove(); send({ regenerate: true }); } },
          icon("refresh-cw"), "Try again")));
      }
      if (alive) {
        setBusy(false);
        refreshTools();
        if (follow) toEnd();
      }
    }
  }

  async function* readEvents(response) {
    const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
    let buffer = "";
    while (true) {
      const { value, done } = await reader.read();
      if (done) return;
      buffer += value;
      const parts = buffer.split("\n\n");
      buffer = parts.pop();
      for (const part of parts) yield JSON.parse(part.slice(6));
    }
  }

  // ------------------------------------------------------------- composer

  const input = el("textarea", {
    rows: 1, placeholder: "Ask anything, in any subject", "aria-label": "Your message", maxLength: 12000,
    oninput: grow,
    onpaste: (event) => {
      const file = [...event.clipboardData.files].find((item) => item.type.startsWith("image/"));
      if (file) {
        event.preventDefault();
        run(null, () => addPhoto(file));
      }
    },
    onkeydown: (event) => {
      if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
        event.preventDefault();
        submit();
      }
    },
  });
  function grow() {
    input.style.height = "auto";
    input.style.height = `${Math.min(input.scrollHeight, 200)}px`;
  }
  function submit() {
    if (controller) return controller.abort();
    const text = input.value;
    if (!text.trim() && !photo) return;
    const image = photo;
    input.value = "";
    showPhoto("");
    grow();
    send({ text, image });
  }
  const sendButton = iconButton("send-horizontal", "Send", submit, { className: "icon-button send" });
  function setBusy(busy) {
    sendButton.replaceChildren(icon(busy ? "square" : "send-horizontal"));
    sendButton.title = busy ? "Stop" : "Send";
    sendButton.setAttribute("aria-label", sendButton.title);
  }

  const modes = select(MODES.map(([value, label, hint]) => [value, `${label}: ${hint.toLowerCase()}`]), chat.mode,
    { "aria-label": "How StudBot should help", className: "mode" });
  const lookUp = el("button.chip", {
    type: "button", "aria-pressed": "false", title: "Look the question up on Wikipedia first",
    onclick: () => lookUp.setAttribute("aria-pressed", String(lookUp.getAttribute("aria-pressed") !== "true")),
  }, icon("globe"), "Look up");

  let photo = "";
  const preview = el("div.attached");
  function showPhoto(image) {
    photo = image;
    preview.replaceChildren(...(image ? [el("div.preview", {}, el("img", { src: image, alt: "Photo to send" }),
      iconButton("x", "Remove photo", () => showPhoto("")))] : []));
  }
  /** Make the photo smaller before sending. 1600 pixels keep handwriting readable. */
  async function addPhoto(file) {
    const bitmap = await createImageBitmap(file).catch(() => {
      throw new Error("This picture could not be opened. Use a JPG or PNG file.");
    });
    const scale = Math.min(1, 1600 / Math.max(bitmap.width, bitmap.height));
    const canvas = el("canvas", { width: Math.max(1, Math.round(bitmap.width * scale)), height: Math.max(1, Math.round(bitmap.height * scale)) });
    const context = canvas.getContext("2d");
    context.fillStyle = "#fff";
    context.fillRect(0, 0, canvas.width, canvas.height);
    context.drawImage(bitmap, 0, 0, canvas.width, canvas.height);
    showPhoto(canvas.toDataURL("image/jpeg", 0.85));
    input.focus();
  }
  const photoPicker = el("input", {
    type: "file", hidden: true, accept: "image/*", "aria-label": "Photo",
    onchange: () => {
      const [file] = photoPicker.files;
      if (file) run(photoButton, () => addPhoto(file));
      photoPicker.value = "";
    },
  });
  const photoButton = el("button.chip", { type: "button", title: "Ask about a photo of a question or a page", onclick: () => photoPicker.click() },
    icon("camera"), "Photo");

  const attached = el("div.attached");
  function showAttached() {
    attached.replaceChildren(...documents.filter((d) => chosen.has(d.id)).map((d) =>
      el("span.chip", {}, icon("file-text"), d.name, iconButton("x", `Remove ${d.name}`, () => { chosen.delete(d.id); showAttached(); }))));
  }
  const filePicker = el("input", {
    type: "file", hidden: true, accept: ".pdf,.docx,.txt,.md,.csv,.json,.py,.java,.c,.cpp,.h,.cs,.js,.ts,.html,.css,.sql",
    onchange: () => run(attach, async () => {
      const [file] = filePicker.files;
      filePicker.value = "";
      if (!file) return;
      const body = new FormData();
      body.append("file", file);
      toast(`Reading ${file.name}`);
      const document = await api("/documents", "POST", body);
      documents.unshift(document);
      chosen.add(document.id);
      showAttached();
      toast("Ready. Ask about it now.");
    }),
  });
  const attach = el("button.chip", {
    type: "button",
    onclick: () => {
      if (!documents.length) return filePicker.click();
      const dialog = formDialog("Use documents in this chat", [
        el("div.checks", {}, documents.map((d) =>
          el("label", {}, el("input", { type: "checkbox", name: `d${d.id}`, checked: chosen.has(d.id) }), d.name))),
        el("button.button", { type: "button", onclick: () => { dialog.close(); filePicker.click(); } }, icon("upload"), "Upload a new one"),
      ], "Use selected", async (values) => {
        chosen.clear();
        documents.forEach((d) => values[`d${d.id}`] && chosen.add(d.id));
        showAttached();
      });
    },
  }, icon("paperclip"), "Documents");

  const Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;
  const mic = Recognition && iconButton("mic", "Speak your question", () => {
    if (recognition) return recognition.stop();
    recognition = new Recognition();
    recognition.lang = SPEECH[state.user.language] || "en-IN";
    recognition.interimResults = true;
    const before = input.value ? `${input.value} ` : "";
    recognition.onresult = (event) => {
      input.value = before + [...event.results].map((result) => result[0].transcript).join("");
      grow();
    };
    recognition.onerror = (event) => event.error !== "aborted" && event.error !== "no-speech" &&
      toast(event.error === "not-allowed" ? "Allow the microphone in your browser first." : "Voice typing is not available right now.", "error");
    recognition.onend = () => {
      recognition = null;
      mic.classList.remove("recording");
    };
    recognition.start();
    mic.classList.add("recording");
  });

  const exportButton = el("button.chip", {
    type: "button",
    onclick: () => {
      const messages = [...list.querySelectorAll(".message")].map((node) =>
        node.message ? `**${state.user.bot_name}:**\n\n${node.message.content}` : `**You:** ${node.textContent}${node.querySelector("img") ? " (with a photo)" : ""}`);
      if (messages.length) download("studbot-chat.md", messages.join("\n\n---\n\n"), "text/markdown");
      else toast("There is nothing to save yet.");
    },
  }, icon("download"), "Save chat");

  const composer = el("div.composer", {},
    preview, attached,
    el("div.input-row", {}, input, mic, sendButton),
    el("div.composer-options", {}, modes, photoButton, attach, lookUp, exportButton, filePicker, photoPicker),
    el("p.fine", {}, "StudBot can make mistakes. Check important facts."));

  showAttached();
  if (chat.messages.length) {
    list.append(...chat.messages.map(messageNode));
    refreshTools();
    const last = list.lastElementChild;
    if (!last.message) {
      const retry = el("div.tools", {}, el("button.chip", { type: "button", onclick: () => { retry.remove(); send({ regenerate: true }); } },
        icon("refresh-cw"), "Get an answer"));
      last.append(retry);
    }
  } else welcome();

  return {
    nodes: [scroller, composer],
    shown: () => {
      toEnd();
      if (matchMedia("(min-width: 800px)").matches) input.focus();
      const draft = sessionStorage.getItem("ask");
      if (draft && !id) {
        sessionStorage.removeItem("ask");
        send({ text: draft });
      }
    },
    cleanUp: () => {
      alive = false;
      controller?.abort();
      recognition?.stop();
      stopSpeaking();
    },
  };
}

function stopSpeaking() {
  window.speechSynthesis?.cancel();
}

function speak(text) {
  if (!window.speechSynthesis) return toast("This browser cannot read aloud.", "error");
  if (speechSynthesis.speaking) return stopSpeaking();
  const plain = text.replace(/```[\s\S]*?```/g, " (code) ").replace(/\[(\d+)\]/g, "").replace(/[#*_`$>|\\]/g, "");
  const language = SPEECH[state.user.language] || "en-IN";
  const voice = speechSynthesis.getVoices().find((item) => item.lang.startsWith(language.slice(0, 2)));
  // Long texts stop early in some browsers, so they are read in short pieces.
  for (const piece of plain.match(/[^.!?।\n]+[.!?।\n]*/g) || []) {
    if (!piece.trim()) continue;
    const speech = new SpeechSynthesisUtterance(piece.trim());
    speech.lang = language;
    if (voice) speech.voice = voice;
    speechSynthesis.speak(speech);
  }
}
