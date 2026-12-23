const element = id => document.getElementById(id);

function node(tag, className, text = "") {
  const result = document.createElement(tag);
  result.className = className;
  result.textContent = text;
  return result;
}

function button(label, className, action) {
  const control = node("button", className, label);
  control.type = "button";
  control.addEventListener("click", action);
  return control;
}

export function createClarifications(api, {focusPassage, draftPosition, restoreDraft}) {
  const sidebar = element("clarifications");
  const dock = element("clarification-dock");
  const drawer = element("clarification-drawer");
  const toggle = element("toggle-clarifications");
  const closeButton = element("close-clarifications");
  const list = element("clarification-cards");
  const empty = element("clarification-empty");
  const count = element("clarification-count");
  const status = element("clarification-status");
  const narrow = matchMedia("(max-width: 1030px)");
  const rendered = new Map();
  let noteId = null;
  let revision = 0;
  let open = false;
  let origin = null;

  function setPlacement() {
    if (narrow.matches) {
      drawer.append(sidebar);
      dock.hidden = true;
      if (open && !drawer.open) drawer.showModal();
    } else {
      dock.append(sidebar);
      if (drawer.open) drawer.close();
      dock.hidden = !open;
    }
  }

  function show() {
    if (open) return;
    origin = {position: draftPosition(), scroll: window.scrollY};
    open = true;
    sidebar.hidden = false;
    toggle.setAttribute("aria-expanded", "true");
    setPlacement();
    closeButton.focus({preventScroll: true});
  }

  function close(restore = true) {
    if (!open) return;
    open = false;
    sidebar.hidden = true;
    dock.hidden = true;
    if (drawer.open) drawer.close();
    toggle.setAttribute("aria-expanded", "false");
    if (restore && origin) {
      restoreDraft(origin.position, true);
      window.scrollTo(0, origin.scroll);
    }
    origin = null;
  }

  function openQuestion(id) {
    show();
    const card = rendered.get(id)?.card;
    card?.focus();
    card?.scrollIntoView({block: "nearest"});
  }

  function sourceOf(question) {
    const source = question.evidence;
    if (source.reply_id) {
      void openSource(source.reply_id, source);
      return;
    }
    if (narrow.matches) close(false);
    focusPassage(source.paragraph_id);
  }

  function makeCard(question) {
    const card = node("article", "clarification-card");
    card.id = `clarification-${question.id}`;
    card.tabIndex = -1;
    const heading = node("h3", "", question.question);
    heading.id = `${card.id}-title`;
    card.setAttribute("aria-labelledby", heading.id);
    const excerpt = node("blockquote", "", question.excerpt || question.evidence.text);
    const jump = button("Go to passage", "quiet clarification-passage", () => sourceOf(question));
    card.append(heading, excerpt, jump);

    if (question.reply) {
      const candidate = question.candidates.find(item => item.id === question.reply.candidate_id);
      const progress = question.status === "submitted" ? "Reply saved · updating memory" : "Reply saved";
      card.append(node("p", "muted clarification-progress", progress));
      const reply = node("p", "clarification-reply", question.reply.text ?? (candidate ? candidate.name : ""));
      if (candidate?.context?.length) reply.append(node("small", "muted", candidate.context.join(" · ")));
      reply.tabIndex = -1;
      card.append(reply);
      return card;
    }

    const error = node("p", "dialog-error clarification-error");
    error.setAttribute("role", "alert");
    error.hidden = true;
    async function send(reply) {
      const requestNote = noteId;
      const buttons = [...card.querySelectorAll("button")];
      for (const control of buttons) control.disabled = true;
      error.hidden = true;
      try {
        const updated = await api(`/api/notes/${requestNote}/clarifications/${question.id}/reply`, "POST", reply);
        if (noteId !== requestNote) return;
        ++revision;
        updateCard(updated);
        updateCount();
        if (open && (document.activeElement === document.body || card.contains(document.activeElement))) {
          rendered.get(question.id)?.card.focus({preventScroll: true});
        }
        status.textContent = "Clarification reply saved.";
      } catch (failure) {
        error.textContent = failure.message || "The reply could not be saved.";
        error.hidden = false;
      } finally {
        for (const control of buttons) control.disabled = false;
      }
    }

    const choices = node("div", "clarification-choices");
    for (const candidate of question.candidates) {
      const choose = button("", "outline clarification-candidate", () => void send({candidate_id: candidate.id}));
      choose.append(node("strong", "", candidate.name), node("small", "muted", candidate.labels.join(" · ")));
      for (const context of candidate.context ?? []) choose.append(node("small", "clarification-context", context));
      choices.append(choose);
    }
    const form = node("form", "clarification-form");
    const text = node("textarea", "clarification-text");
    text.id = `${card.id}-reply`;
    text.required = true;
    text.maxLength = 2000;
    text.rows = 3;
    const label = node("label", "", "Your clarification");
    label.htmlFor = text.id;
    const submit = node("button", "primary clarification-submit", "Send reply");
    submit.type = "submit";
    form.append(label, text, submit);
    form.hidden = true;
    form.addEventListener("submit", (event) => {
      event.preventDefault();
      if (text.value.trim()) void send({text: text.value.trim()});
    });
    const actions = node("div", "clarification-actions");
    actions.append(
      button("Write another answer", "outline clarification-write", () => {
        form.hidden = false;
        text.focus();
      }),
      button("Leave unanswered", "quiet clarification-leave", () => close()),
    );
    card.append(choices, actions, form, error);
    return card;
  }

  function updateCard(question) {
    const previous = rendered.get(question.id);
    if (previous && JSON.stringify(previous.question) === JSON.stringify(question)) return;
    if (previous?.question.reply && previous.question.status === "submitted" && question.status === "resolved") {
      previous.card.querySelector(".clarification-progress").textContent = "Reply saved";
      previous.question = question;
      return;
    }
    const card = makeCard(question);
    if (previous) previous.card.replaceWith(card);
    else list.append(card);
    rendered.set(question.id, {question, card});
  }

  function updateCount() {
    const pending = new Map();
    for (const {question} of rendered.values()) {
      if (question.status !== "pending") continue;
      const paragraphId = question.evidence.paragraph_id;
      if (!pending.has(paragraphId)) pending.set(paragraphId, []);
      pending.get(paragraphId).push(question.id);
    }
    const total = [...pending.values()].reduce((sum, items) => sum + items.length, 0);
    if (count.textContent !== String(total)) {
      count.textContent = String(total);
      status.textContent = total === 1 ? "One clarification pending." : `${total} clarifications pending.`;
      toggle.setAttribute("aria-label", `Clarifications, ${total} pending`);
    }
    count.hidden = !total;
    empty.hidden = !!rendered.size;
    for (const paragraph of document.querySelectorAll(".paragraph")) {
      const paragraphId = paragraph.id.slice("paragraph-".length);
      const id = pending.get(paragraphId)?.[0];
      const prior = paragraph.querySelector(".paragraph-clarification");
      if (prior?.dataset.questionId === id) continue;
      prior?.remove();
      if (!id) continue;
      const marker = button("Clarification", "quiet paragraph-clarification", () => openQuestion(id));
      marker.dataset.questionId = id;
      paragraph.append(marker);
    }
  }

  async function refresh() {
    if (!noteId) return false;
    const request = ++revision;
    try {
      const questions = await api(`/api/notes/${noteId}/clarifications`);
      if (request !== revision) return false;
      for (const question of questions) updateCard(question);
      empty.textContent = "No clarifications for this note.";
      updateCount();
      return true;
    } catch (error) {
      if (request === revision && !rendered.size) {
        empty.textContent = error.message || "Clarifications could not be loaded.";
      }
      return false;
    }
  }

  function setNote(id) {
    close(false);
    noteId = id;
    rendered.clear();
    list.replaceChildren();
    count.textContent = "";
    count.hidden = true;
    status.textContent = "";
    toggle.removeAttribute("aria-label");
    empty.textContent = "Loading clarifications…";
    empty.hidden = false;
    void refresh();
  }

  async function openSource(id, citation) {
    if (!rendered.get(id)?.question.reply && !await refresh()) return false;
    const target = rendered.get(id)?.card.querySelector(".clarification-reply");
    if (!target) return false;
    const reply = rendered.get(id).question.reply.text;
    if (reply && Number.isInteger(citation?.start) && Number.isInteger(citation?.end)) {
      const characters = [...reply];
      target.replaceChildren(
        characters.slice(0, citation.start).join(""),
        node("mark", "", characters.slice(citation.start, citation.end).join("")),
        characters.slice(citation.end).join(""),
      );
    }
    show();
    target.focus();
    target.scrollIntoView({block: "nearest"});
    return true;
  }

  toggle.addEventListener("click", () => open ? close() : show());
  closeButton.addEventListener("click", () => close());
  narrow.addEventListener("change", setPlacement);
  drawer.addEventListener("cancel", (event) => {
    event.preventDefault();
    close();
  });
  sidebar.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && !narrow.matches) close();
  });
  window.setInterval(() => {
    if (!document.hidden) void refresh();
  }, 1000);

  return {setNote, close, refresh, openSource};
}
