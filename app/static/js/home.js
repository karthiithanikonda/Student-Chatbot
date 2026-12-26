// The home page: what to do today and recent progress.

import { api, el, icon, run, shortDate, state } from "./core.js";

function activityChart(days) {
  const most = Math.max(...days.map((day) => day.count), 1);
  const total = days.reduce((sum, day) => sum + day.count, 0);
  return el("div.bars", { role: "img", "aria-label": `${total} activities in the last 14 days` },
    days.map((day) => el("div.bar-slot", { title: `${shortDate(day.date)}: ${day.count}` },
      el(`div.bar${day.count ? "" : ".none"}`, { style: `height:${day.count ? Math.max(8, (100 * day.count) / most) : 3}%` }))));
}

export function taskRow(task, changed) {
  const box = el("input", {
    type: "checkbox", checked: Boolean(task.done), "aria-label": `Done: ${task.title}`,
    onchange: () => run(box, async () => {
      try {
        await api(`/tasks/${task.id}`, "PATCH", { done: box.checked });
        task.done = box.checked;
        row.classList.toggle("done", box.checked);
        changed?.();
      } catch (error) {
        box.checked = !box.checked;
        throw error;
      }
    }),
  });
  const row = el(`div.task${task.done ? ".done" : ""}`, {}, box,
    el("div", {}, el("strong", {}, task.title), task.details && el("p", {}, task.details),
      el("small", {}, [task.plan, `${task.minutes} min`, task.late && `late since ${shortDate(task.due)}`].filter(Boolean).join(" · "))));
  return row;
}

export async function homeView() {
  const data = await api("/dashboard");
  const ask = el("input", { name: "question", placeholder: "Ask a question", "aria-label": "Ask a question", maxLength: 2000, required: true });
  const stat = (value, label, href) => el(href ? "a.stat" : "div.stat", { href }, el("b", {}, String(value)), el("span", {}, label));
  return [
    el("section.hero", {},
      el("h1", {}, `Hello, ${state.user.name.split(" ")[0]}`),
      el("p", {}, data.streak > 0 ? [icon("flame"), ` ${data.streak} day${data.streak > 1 ? "s" : ""} in a row. Keep it going.`]
        : "Ask one question today to start a streak."),
      el("form.ask", {
        onsubmit: (event) => {
          event.preventDefault();
          sessionStorage.setItem("ask", ask.value);
          location.hash = "#/chat";
        },
      }, ask, el("button.button.accent", { type: "submit" }, "Ask"))),
    !state.aiReady && el("p.notice", {}, "No AI service is connected yet. ",
      state.user.is_admin ? el("a", { href: "#/admin" }, "Connect one under Admin") : "Ask your administrator to connect one."),
    el("div.stats", {},
      stat(data.questions, "questions asked"),
      stat(data.documents, "documents", "#/documents"),
      stat(data.due_cards, "cards to review", "#/cards"),
      stat(data.quiz_average === null ? "–" : `${data.quiz_average}%`, "quiz average", "#/quizzes")),
    el("div.columns", {},
      el("section.panel", {}, el("h2", {}, "Today's tasks"),
        data.tasks.length ? data.tasks.map((task) => taskRow(task))
          : el("p.muted", {}, "Nothing is due. ", el("a", { href: "#/planner" }, "Make a study plan"))),
      el("div", {},
        el("section.panel", {}, el("h2", {}, "Last 14 days"), activityChart(data.activity),
          el("div.bar-ends", {}, el("span", {}, shortDate(data.activity[0].date)), el("span", {}, "Today"))),
        data.recent_quizzes.length > 0 && el("section.panel", {}, el("h2", {}, "Recent quizzes"),
          data.recent_quizzes.map((quiz) => el("div.line", {}, el("span", {}, quiz.title), el("b", {}, `${quiz.score}/${quiz.total}`)))))),
  ].filter(Boolean);
}
