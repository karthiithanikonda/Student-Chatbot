// Documents, quizzes, flashcards, planner and notes.

import {
  api, confirmDialog, deckDialog, el, empty, field, formDialog, icon, iconButton, pageHead, quizDialog, renderMarkdown,
  run, shortDate, state, today, toast,
} from "./core.js";
import { taskRow } from "./home.js";

const reload = () => window.dispatchEvent(new HashChangeEvent("hashchange"));

function remove(path, what, name) {
  return iconButton("trash-2", "Delete", () =>
    confirmDialog(`Delete this ${what}?`, `"${name}" will be deleted permanently.`, "Delete", async () => {
      await api(path, "DELETE");
      reload();
    }));
}

function needsAI(action) {
  return () => {
    if (state.aiReady) return action().catch((error) => toast(error.message, "error"));
    toast(state.user.is_admin ? "Connect an AI service under Admin first." : "Your administrator has to connect an AI service first.", "error");
  };
}

// ---------------------------------------------------------------- documents

export async function documentsView() {
  const documents = await api("/documents");
  const picker = el("input", {
    type: "file", hidden: true, multiple: true,
    accept: ".pdf,.docx,.txt,.md,.csv,.json,.py,.java,.c,.cpp,.h,.cs,.js,.ts,.html,.css,.sql",
    onchange: () => upload([...picker.files]),
  });
  const button = el("button.button.primary", { type: "button", onclick: () => picker.click() }, icon("upload"), "Upload");
  const upload = (files) => files.length && run(button, async () => {
    let added = 0;
    for (const file of files) {
      const body = new FormData();
      body.append("file", file);
      try {
        await api("/documents", "POST", body);
        added += 1;
      } catch (error) {
        toast(`${file.name}: ${error.message}`, "error");
      }
    }
    if (added) {
      toast(`${added} document${added > 1 ? "s" : ""} added`);
      reload();
    }
  });
  const drop = el("div.drop", {
    ondragover: (event) => { event.preventDefault(); drop.classList.add("over"); },
    ondragleave: () => drop.classList.remove("over"),
    ondrop: (event) => {
      event.preventDefault();
      drop.classList.remove("over");
      upload([...event.dataTransfer.files]);
    },
  }, "Drop PDF, Word, text or code files here");
  return [
    pageHead("Documents", "Upload your notes and books, then ask questions about them.", button, picker),
    drop,
    ...(documents.length ? documents.map((d) =>
      el("article.item", {}, icon("file-text"),
        el("div.grow", {}, el("strong", {}, d.name),
          el("small", {}, [d.pages && `${d.pages} page${d.pages > 1 ? "s" : ""}`, `${Math.max(1, Math.round(d.size / 1024))} KB`, shortDate(d.created_at)].filter(Boolean).join(" · "))),
        el("button.chip", { type: "button", onclick: needsAI(() => quizDialog({ document_id: d.id })) }, icon("list-checks"), "Quiz"),
        el("button.chip", { type: "button", onclick: needsAI(() => deckDialog({ document_id: d.id })) }, icon("layers"), "Flashcards"),
        remove(`/documents/${d.id}`, "document", d.name)))
      : [el("p.muted", {}, "No documents yet. In a chat, press Documents to choose which ones StudBot should use.")]),
  ];
}

// ------------------------------------------------------------------ quizzes

export async function quizzesView() {
  const quizzes = await api("/quizzes");
  const make = el("button.button.primary", { type: "button", onclick: needsAI(() => quizDialog()) }, icon("sparkles"), "New quiz");
  if (!quizzes.length) return [empty("Test what you know", "StudBot writes a quiz about any topic or document and explains every answer.", make)];
  return [
    pageHead("Quizzes", null, make),
    ...quizzes.map((quiz) => el("article.item", {},
      el("a.grow", { href: `#/quizzes/${quiz.id}` }, el("strong", {}, quiz.title),
        el("small", {}, `${quiz.count} questions · ${quiz.difficulty} · ${quiz.attempts ? `best ${quiz.best}%` : "not taken yet"}`)),
      el("a.chip", { href: `#/quizzes/${quiz.id}` }, quiz.attempts ? "Take again" : "Start"),
      remove(`/quizzes/${quiz.id}`, "quiz", quiz.title))),
  ];
}

export async function quizView(id) {
  const quiz = await api(`/quizzes/${id}`);
  const answers = quiz.questions.map(() => null);
  const holder = el("div.quiz");
  let index = 0;

  function question() {
    const current = quiz.questions[index];
    const last = index === quiz.questions.length - 1;
    const finish = el("button.button.primary", {
      type: "button",
      onclick: () => {
        if (!last) { index += 1; return question(); }
        const open = answers.filter((answer) => answer === null).length;
        const submit = async () => result(await api(`/quizzes/${id}/attempts`, "POST", { answers }));
        if (open) confirmDialog("Finish the quiz?", `${open} question${open > 1 ? "s are" : " is"} not answered.`, "Finish", submit);
        else run(finish, submit);
      },
    }, last ? "Finish" : "Next");
    holder.replaceChildren(
      el("progress", { max: quiz.questions.length, value: index + 1, "aria-label": "Progress" }),
      el("p.muted", {}, `Question ${index + 1} of ${quiz.questions.length}`),
      renderMarkdown(el("div.question"), current.question),
      el("div.options", { role: "radiogroup" }, current.options.map((option, number) =>
        el("button.option", {
          type: "button", role: "radio", "aria-checked": String(answers[index] === number),
          onclick: () => { answers[index] = number; question(); },
        }, el("b", {}, "ABCD"[number]), renderMarkdown(el("div"), option)))),
      el("div.actions.spread", {},
        el("button.button", { type: "button", disabled: index === 0, onclick: () => { index -= 1; question(); } }, "Back"), finish));
  }

  function result(data) {
    const percent = Math.round((100 * data.score) / data.total);
    holder.replaceChildren(
      el("div.score", {}, el("b", {}, `${percent}%`), el("p", {}, `${data.score} of ${data.total} correct`)),
      el("div.actions", {},
        el("button.button", { type: "button", onclick: reload }, "Take again"),
        data.score < data.total && el("button.button.primary", {
          type: "button",
          onclick: (event) => run(event.currentTarget, async () => {
            const deck = await api(`/quizzes/${id}/mistakes`, "POST");
            location.hash = `#/cards/${deck.id}`;
          }),
        }, "Practise my mistakes")),
      ...data.questions.map((item, number) => {
        const given = data.answers[number];
        const correct = given === item.answer;
        return el(`section.panel.review.${correct ? "right" : "wrong"}`, {},
          el("p.verdict", {}, correct ? "Correct" : given === null ? "Not answered" : "Wrong"),
          renderMarkdown(el("div"), item.question),
          !correct && given !== null && el("div.answer", {}, el("small", {}, "Your answer"), renderMarkdown(el("div"), item.options[given])),
          el("div.answer", {}, el("small", {}, "Correct answer"), renderMarkdown(el("div"), item.options[item.answer])),
          item.explanation && renderMarkdown(el("div.explanation"), item.explanation));
      }));
    document.getElementById("main").scrollTop = 0;
  }

  question();
  return [pageHead(quiz.title, null, el("a.button", { href: "#/quizzes" }, "All quizzes")), holder];
}

// --------------------------------------------------------------- flashcards

export async function cardsView() {
  const decks = await api("/decks");
  const actions = [
    el("button.button", {
      type: "button",
      onclick: () => formDialog("New deck", field("Title", el("input", { name: "title", required: true, maxLength: 160 })), "Create",
        async (values) => { location.hash = `#/cards/${(await api("/decks", "POST", values)).id}`; }),
    }, icon("plus"), "Empty deck"),
    el("button.button.primary", { type: "button", onclick: needsAI(() => deckDialog()) }, icon("sparkles"), "Make with AI"),
  ];
  if (!decks.length) return [empty("Remember it for good", "Each card comes back just before you would forget it.", ...actions)];
  return [
    pageHead("Flashcards", null, ...actions),
    ...decks.map((deck) => el("article.item", {},
      el("a.grow", { href: `#/cards/${deck.id}` }, el("strong", {}, deck.title), el("small", {}, `${deck.count} cards`)),
      deck.due > 0 && el("a.chip.strong", { href: `#/cards/${deck.id}` }, `${deck.due} to review`),
      remove(`/decks/${deck.id}`, "deck", deck.title))),
  ];
}

export async function deckView(id) {
  const deck = await api(`/decks/${id}`);
  const due = () => deck.cards.filter((card) => !card.due || card.due <= today());
  const practice = el("section");
  const list = el("section");

  function practise(queue, flipped = false) {
    if (!queue.length) {
      return practice.replaceChildren(el("div.done-note", {}, icon("check"),
        deck.cards.length ? "All reviewed for today. Come back tomorrow." : "Add your first card below."));
    }
    const card = queue[0];
    const rate = (rating) => (event) => run(event.currentTarget, async () => {
      Object.assign(card, await api(`/cards/${card.id}/review`, "POST", { rating }));
      const rest = queue.slice(1);
      practise(rating === "again" ? [...rest, card] : rest);
    });
    practice.replaceChildren(
      el("p.muted", {}, `${queue.length} to review`),
      el(`div.flashcard${flipped ? ".flipped" : ""}`, {},
        renderMarkdown(el("div.front"), card.front),
        flipped && renderMarkdown(el("div.back"), card.back)),
      flipped
        ? el("div.ratings", {}, [["again", "Again"], ["hard", "Hard"], ["good", "Good"], ["easy", "Easy"]].map(([rating, label]) =>
            el(`button.button.${rating}`, { type: "button", onclick: rate(rating) }, label)))
        : el("div.ratings", {}, el("button.button.primary", { type: "button", onclick: () => practise(queue, true) }, "Show answer")));
  }

  function showList() {
    list.replaceChildren(el("h2", {}, `All cards (${deck.cards.length})`), ...deck.cards.map((card) =>
      el("article.item", {}, el("div.grow", {}, renderMarkdown(el("div.strong-text"), card.front), renderMarkdown(el("div.muted"), card.back)),
        iconButton("trash-2", "Delete card", (event) => run(event.currentTarget, async () => {
          await api(`/cards/${card.id}`, "DELETE");
          deck.cards.splice(deck.cards.indexOf(card), 1);
          showList();
          practise(due());
        })))));
  }

  practise(due());
  showList();
  return [
    pageHead(deck.title, null, el("a.button", { href: "#/cards" }, "All decks"), el("button.button", {
      type: "button",
      onclick: () => formDialog("New card", [
        field("Front", el("textarea", { name: "front", required: true, rows: 2, maxLength: 1500 })),
        field("Back", el("textarea", { name: "back", required: true, rows: 4, maxLength: 3000 })),
      ], "Add card", async (values) => {
        deck.cards.push(await api(`/decks/${id}/cards`, "POST", values));
        showList();
        practise(due());
      }),
    }, icon("plus"), "Add card")),
    practice, list,
  ];
}

// ------------------------------------------------------------------ planner

export async function plannerView() {
  const plans = await api("/plans");
  const actions = [
    el("button.button", {
      type: "button",
      onclick: () => formDialog("New plan", field("Title", el("input", { name: "title", required: true, maxLength: 160 })), "Create",
        async (values) => { await api("/plans", "POST", values); reload(); }),
    }, icon("plus"), "Empty plan"),
    el("button.button.primary", {
      type: "button",
      onclick: needsAI(async () => formDialog("Make a study plan", [
        field("Goal or exam", el("input", { name: "goal", required: true, minLength: 3, maxLength: 300, placeholder: "For example: Data Structures semester exam" })),
        field("Topics to cover", el("textarea", { name: "topics", rows: 3, maxLength: 2000, placeholder: "Leave empty and StudBot will choose the usual topics" })),
        el("div.row", {},
          field("Last day", el("input", { name: "end_date", type: "date", required: true, min: today(), max: today(89), value: today(13) })),
          field("Minutes a day", el("input", { name: "minutes_per_day", type: "number", min: 15, max: 720, step: 15, value: 60, required: true }))),
      ], "Make plan", async (values) => {
        await api("/plans/generate", "POST", { ...values, minutes_per_day: Number(values.minutes_per_day) });
        reload();
      })),
    }, icon("sparkles"), "Make with AI"),
  ];
  if (!plans.length) return [empty("Plan your exam", "Say what you are preparing for and how much time you have. StudBot spreads the work over your days.", ...actions)];

  return [pageHead("Planner", null, ...actions), ...plans.map((plan, number) => {
    const progress = el("progress", { "aria-label": "Tasks done" });
    const count = el("small");
    const update = () => {
      const done = plan.tasks.filter((task) => task.done).length;
      progress.max = Math.max(plan.tasks.length, 1);
      progress.value = done;
      count.textContent = `${done} of ${plan.tasks.length} done`;
    };
    update();
    const days = Map.groupBy ? Map.groupBy(plan.tasks, (task) => task.due) : plan.tasks.reduce((map, task) =>
      map.set(task.due, [...(map.get(task.due) || []), task]), new Map());
    return el("details.panel.plan", { open: number === 0 },
      el("summary", {}, el("strong", {}, plan.title), count, progress),
      ...[...days].map(([day, tasks]) => el("div.day", {},
        el(`h3${day === today() ? ".now" : ""}`, {}, day === today() ? "Today" : new Date(`${day}T00:00`).toLocaleDateString(undefined, { weekday: "short", day: "numeric", month: "short" })),
        el("div", {}, tasks.map((task) => {
          const row = taskRow(task, update);
          row.append(iconButton("trash-2", "Delete task", (event) => run(event.currentTarget, async () => {
            await api(`/tasks/${task.id}`, "DELETE");
            plan.tasks.splice(plan.tasks.indexOf(task), 1);
            row.remove();
            update();
          })));
          return row;
        })))),
      el("div.actions", {},
        el("button.button", {
          type: "button",
          onclick: () => formDialog("New task", [
            field("Task", el("input", { name: "title", required: true, maxLength: 200 })),
            field("Details", el("textarea", { name: "details", rows: 2, maxLength: 2000 })),
            el("div.row", {}, field("Day", el("input", { name: "due", type: "date", required: true, value: today() })),
              field("Minutes", el("input", { name: "minutes", type: "number", min: 5, max: 600, value: 30, required: true }))),
          ], "Add task", async (values) => {
            await api(`/plans/${plan.id}/tasks`, "POST", { ...values, minutes: Number(values.minutes) });
            reload();
          }),
        }, icon("plus"), "Add task"),
        remove(`/plans/${plan.id}`, "plan", plan.title)));
  })];
}

// -------------------------------------------------------------------- notes

export async function notesView() {
  const notes = await api("/notes");
  const edit = (note) => formDialog(note ? "Edit note" : "New note", [
    field("Title", el("input", { name: "title", required: true, maxLength: 160, value: note?.title || "" })),
    field("Text", el("textarea", { name: "content", rows: 14, maxLength: 100000, value: note?.content || "" }), "You can use Markdown and $formulas$."),
  ], "Save", async (values) => {
    await api(note ? `/notes/${note.id}` : "/notes", note ? "PUT" : "POST", values);
    reload();
  });
  const add = el("button.button.primary", { type: "button", onclick: () => edit() }, icon("plus"), "New note");
  if (!notes.length) return [empty("Keep what matters", "Write your own notes, or save any answer from a chat.", add)];
  return [pageHead("Notes", null, add), ...notes.map((note) => {
    const body = el("div");
    return el("details.panel", {
      ontoggle: (event) => event.currentTarget.open && !body.childNodes.length && renderMarkdown(body, note.content),
    }, el("summary", {}, el("strong", {}, note.title), el("small", {}, shortDate(note.updated_at))), body,
      el("div.actions", {},
        el("button.button", { type: "button", onclick: () => edit(note) }, icon("pencil"), "Edit"),
        el("button.button", {
          type: "button",
          onclick: (event) => {
            const button = event.currentTarget;
            needsAI(() => run(button, async () => {
              const { summary } = await api(`/notes/${note.id}/summary`, "POST");
              formDialog("Summary", renderMarkdown(el("div.summary"), summary), "Save as new note", async () => {
                await api("/notes", "POST", { title: `Summary: ${note.title}`.slice(0, 160), content: summary });
                reload();
              });
            }))();
          },
        }, icon("sparkles"), "Summarise"),
        note.content && el("button.button", { type: "button", onclick: needsAI(() => quizDialog({ source_text: note.content })) }, icon("list-checks"), "Quiz me"),
        remove(`/notes/${note.id}`, "note", note.title)));
  })];
}
