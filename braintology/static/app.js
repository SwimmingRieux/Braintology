import {createClaimInspector} from "./claim-inspector.js";
import {createClarifications} from "./clarifications.js";

const element = (id) => document.getElementById(id);
const navigation = element("navigation");
const navigationToggle = element("toggle-navigation");
const narrowScreen = window.matchMedia("(max-width: 700px)");
const tree = element("note-tree");
const draft = element("draft");
const finishButton = element("finish-paragraph");
const askButton = element("ask-memory");
const memoryDialog = element("memory-dialog");
const memoryQuestion = element("memory-question");
const retryButton = element("retry-save");
const formatting = [...document.querySelectorAll("[data-format]")];
const createDialog = element("new-note-dialog");
const searchDialog = element("search-dialog");
const searchInput = element("search-input");
const searchResults = element("search-results");
const expandedFolders = new Set(["Diary"]);
const dateFormat = new Intl.DateTimeFormat(undefined, {dateStyle: "medium"});
let notes = [];
let current = null;
let navigating = false;
let committing = false;
let selection = null;
let saveTimer;
let searchTimer;
let searchRequest = 0;
let treePrefix = "";
let prefixTime = 0;
let promptMarker = null;
let promptPosition = null;
let citationReturn = null;
const pendingAnswers = new Set();

async function api(path, method = "GET", body = undefined) {
  const data = body === undefined ? undefined : JSON.stringify(body);
  const response = await fetch(path, {
    method,
    headers: data === undefined ? undefined : {"Content-Type": "application/json"},
    body: data,
    keepalive: data !== undefined && new Blob([data]).size < 60_000,
  });
  const result = await response.json();
  if (!response.ok) throw new Error(result.error);
  return result;
}

const inspectClaims = createClaimInspector(api, openCitation);
const clarifications = createClarifications(api, {focusPassage, draftPosition, restoreDraft});

function setNavigation(visible) {
  navigation.hidden = !visible;
  element("layout").classList.toggle("navigation-hidden", !visible);
  navigationToggle.setAttribute("aria-expanded", String(visible));
  navigationToggle.textContent = visible ? "Hide notes" : "Show notes";
}

function treeEntry(label, kind, key) {
  const item = document.createElement("li");
  item.className = "tree-item";
  item.setAttribute("role", "treeitem");
  item.setAttribute("aria-label", label);
  item.tabIndex = -1;
  item.dataset.key = `${kind}:${key}`;
  item.dataset[kind] = key;
  const row = document.createElement("div");
  row.className = "tree-label";
  const indicator = document.createElement("span");
  indicator.className = "tree-indicator";
  indicator.setAttribute("aria-hidden", "true");
  indicator.textContent = kind === "folder" ? "▸" : "·";
  const name = document.createElement("span");
  name.textContent = label;
  row.append(indicator, name);
  item.append(row);
  return item;
}

function expandItem(item, expanded) {
  const folder = item.dataset.folder;
  if (expanded) expandedFolders.add(folder);
  else expandedFolders.delete(folder);
  item.setAttribute("aria-expanded", String(expanded));
  item.lastElementChild.hidden = !expanded;
  item.firstElementChild.firstElementChild.textContent = expanded ? "▾" : "▸";
}

function renderTree() {
  const focusedKey = tree.contains(document.activeElement) ? document.activeElement.dataset.key : null;
  const folders = new Map();
  tree.replaceChildren();
  element("tree-empty").hidden = notes.length !== 0;
  for (const note of notes) {
    let path = "";
    let group = tree;
    for (const part of note.folder.split("/")) {
      path = path ? `${path}/${part}` : part;
      if (!folders.has(path)) {
        const item = treeEntry(part, "folder", path);
        const children = document.createElement("ul");
        children.setAttribute("role", "group");
        item.append(children);
        group.append(item);
        expandItem(item, expandedFolders.has(path));
        folders.set(path, children);
      }
      group = folders.get(path);
    }
    const item = treeEntry(note.title, "note", note.id);
    item.setAttribute("aria-selected", String(note.id === current?.note.id));
    group.append(item);
  }
  const visible = treeItems();
  const active = visible.find((item) => item.dataset.key === focusedKey)
    ?? visible.find((item) => item.dataset.note === current?.note.id)
    ?? visible[0];
  if (active) focusTreeItem(active, Boolean(focusedKey));
}

function treeItems() {
  return [...tree.querySelectorAll('[role="treeitem"]')].filter((item) => !item.closest("[hidden]"));
}

function focusTreeItem(item, focus = true) {
  const prior = tree.querySelector('[tabindex="0"]');
  if (prior) prior.tabIndex = -1;
  item.tabIndex = 0;
  if (focus) item.focus();
}

function activateTreeItem(item) {
  if (item.dataset.folder) expandItem(item, item.getAttribute("aria-expanded") !== "true");
  else openNote(item.dataset.note);
}

function treeKey(event) {
  const item = event.target.closest('[role="treeitem"]');
  if (!item) return;
  const items = treeItems();
  const index = items.indexOf(item);
  let next;
  switch (event.key) {
    case "ArrowUp": next = items[index - 1]; break;
    case "ArrowDown": next = items[index + 1]; break;
    case "Home": next = items[0]; break;
    case "End": next = items.at(-1); break;
    case "ArrowRight":
      if (item.getAttribute("aria-expanded") === "false") expandItem(item, true);
      else if (item.getAttribute("aria-expanded") === "true") next = item.lastElementChild.firstElementChild;
      break;
    case "ArrowLeft":
      if (item.getAttribute("aria-expanded") === "true") expandItem(item, false);
      else if (item.parentElement !== tree) next = item.parentElement.parentElement;
      break;
    case "Enter":
    case " ": activateTreeItem(item); break;
    default: {
      if (event.key.length !== 1 || event.ctrlKey || event.metaKey || event.altKey) return;
      const now = performance.now();
      const letter = event.key.toLocaleLowerCase();
      treePrefix = (now - prefixTime < 650 ? treePrefix : "") + letter;
      prefixTime = now;
      const siblings = [...item.parentElement.children];
      const at = siblings.indexOf(item);
      next = [...siblings.slice(at + 1), ...siblings.slice(0, at + 1)].find(
        (sibling) => sibling.getAttribute("aria-label").toLocaleLowerCase().startsWith(treePrefix),
      );
    }
  }
  event.preventDefault();
  if (next) focusTreeItem(next);
}

function showError(message = "") {
  const error = element("workspace-error");
  error.textContent = message;
  error.hidden = !message;
}

function setStatus(message, failed = false) {
  const status = element("save-status");
  status.textContent = message;
  status.dataset.error = String(failed);
  retryButton.hidden = !failed;
}

function renderParagraph(paragraph) {
  const block = document.createElement("div");
  block.className = "paragraph";
  block.id = `paragraph-${paragraph.id}`;
  block.dataset.position = paragraph.position;
  block.tabIndex = -1;
  block.innerHTML = paragraph.html;
  return block;
}

function recoveryDraft(id, update) {
  const key = `braintology:draft:${id}`;
  try {
    if (update === null) sessionStorage.removeItem(key);
    else if (update !== undefined) sessionStorage.setItem(key, JSON.stringify(update));
    else return JSON.parse(sessionStorage.getItem(key));
  } catch {
    // The diary remains usable when the browser blocks storage.
  }
  return null;
}

function recordDraft(state) {
  const html = draft.innerHTML;
  const pending = state.saving || state.pendingCommit || html !== state.savedHtml;
  recoveryDraft(state.note.id, pending ? {
    html, revision: state.note.revision, attempt: state.attempt, pendingCommit: state.pendingCommit,
  } : null);
}

function showNote(note) {
  current = {note, savedHtml: note.draft, saving: null, attempt: null, pendingCommit: null};
  const recovery = recoveryDraft(note.id);
  const wasCommitted = recovery?.pendingCommit && note.paragraphs.some((item) => item.id === recovery.pendingCommit);
  const unsaved = recovery && !wasCommitted && recovery.html !== note.draft;
  if (unsaved) {
    current.pendingCommit = recovery.pendingCommit;
    if (recovery.revision !== note.revision && recovery.attempt !== note.draft) {
      current.note.revision = recovery.revision;
    }
  } else recoveryDraft(note.id, null);
  selection = null;
  const date = element("note-date");
  date.dateTime = note.created_at;
  date.textContent = dateFormat.format(new Date(note.created_at));
  element("note-title").textContent = note.title;
  element("note-folder").textContent = note.folder.split("/").join(" / ");
  element("paragraphs").replaceChildren(...note.paragraphs.map(renderParagraph));
  for (const answer of note.answers) placeAnswer(answer, false);
  draft.innerHTML = unsaved ? recovery.html : note.draft;
  element("empty-state").hidden = true;
  element("note").hidden = false;
  clarifications.setNote(note.id);
  document.title = `${note.title} · Braintology`;
  setStatus(unsaved ? "Saving draft…" : "Saved");
  if (unsaved) saveTimer = setTimeout(saveDraft, 180);
  let path = "";
  for (const part of note.folder.split("/")) {
    path = path ? `${path}/${part}` : part;
    expandedFolders.add(path);
  }
  renderTree();
}

function paragraphHasText() {
  return draft.textContent.replace(/[\u200b\ufeff]/g, "").trim() !== "";
}

function updateEditorControls() {
  const locked = navigating || committing;
  draft.contentEditable = String(!locked);
  draft.setAttribute("aria-busy", String(committing));
  finishButton.disabled = locked || !paragraphHasText();
  askButton.disabled = locked;
  for (const button of formatting) button.disabled = locked;
}

async function saveDraft() {
  clearTimeout(saveTimer);
  const state = current;
  if (!state || committing) return true;
  while (state.saving) {
    if (!await state.saving) return false;
  }
  if (state !== current) return true;
  const html = draft.innerHTML;
  if (html === state.savedHtml) {
    setStatus("Saved");
    return true;
  }
  state.attempt = html;
  setStatus("Saving draft…");
  state.saving = (async () => {
    try {
      const result = await api(`/api/notes/${state.note.id}/draft`, "PUT", {html, revision: state.note.revision});
      state.note.revision = result.revision;
      state.note.draft = result.draft;
      state.savedHtml = html;
      setStatus(draft.innerHTML === html ? "Saved" : "Saving draft…");
      return true;
    } catch (error) {
      setStatus(error.message || "The draft could not be saved.", true);
      return false;
    } finally {
      state.saving = null;
      recordDraft(state);
    }
  })();
  recordDraft(state);
  return state.saving;
}

function onDraftInput() {
  if (!current || committing) return;
  if (current.pendingCommit && current.attempt !== draft.innerHTML) current.pendingCommit = null;
  clearTimeout(saveTimer);
  recordDraft(current);
  updateEditorControls();
  setStatus("Saving draft…");
  saveTimer = setTimeout(saveDraft, 180);
}

function citationRange(paragraph, citation) {
  if (!Number.isInteger(citation.start) || !Number.isInteger(citation.end)) return null;
  const prose = current.note.paragraphs.find((item) => item.id === citation.paragraph_id)?.text;
  if (!prose || [...prose].slice(citation.start, citation.end).join("") !== citation.text) return null;

  // Match the diary parser's text, including breaks and block boundaries.
  const blocks = new Set(["DIV", "P", "OL", "UL", "LI"]);
  const parts = [];
  let length = 0;
  function append(text, node = null) {
    if (!text) return;
    const characters = [...text];
    parts.push({text, node, characters, start: length});
    length += characters.length;
  }
  function separate() {
    if (parts.length && !parts.at(-1).text.endsWith("\n")) append("\n");
  }
  function visit(node) {
    if (node.nodeType === Node.TEXT_NODE) append(node.data, node);
    else if (node.tagName === "BR") append("\n");
    else if (node.nodeType === Node.ELEMENT_NODE) {
      const block = blocks.has(node.tagName);
      if (block) separate();
      for (const child of node.childNodes) visit(child);
      if (block) separate();
    }
  }
  for (const child of paragraph.childNodes) visit(child);
  const rendered = parts.map((part) => part.text).join("");
  const leading = rendered.indexOf(prose);
  if (leading < 0) return null;
  const prefix = [...rendered.slice(0, leading)].length;
  const start = prefix + citation.start;
  const end = prefix + citation.end;
  const hits = parts.filter((part) => part.node && part.start < end && part.start + part.characters.length > start);
  if (!hits.length) return null;
  const first = hits[0];
  const last = hits.at(-1);
  const range = document.createRange();
  range.setStart(first.node, first.characters.slice(0, Math.max(0, start - first.start)).join("").length);
  range.setEnd(last.node, last.characters.slice(0, end - last.start).join("").length);
  return range;
}

function focusPassage(paragraphId, citation = null) {
  CSS.highlights?.delete("citation-passage");
  const paragraph = paragraphId ? element(`paragraph-${paragraphId}`) : null;
  if (!paragraph) {
    draft.focus();
    return;
  }
  const range = citation && citationRange(paragraph, citation);
  if (!range) {
    paragraph.focus();
    return;
  }
  paragraph.focus({preventScroll: true});
  if (CSS.highlights) CSS.highlights.set("citation-passage", new Highlight(range));
  else {
    const active = window.getSelection();
    active.removeAllRanges();
    active.addRange(range);
  }
  const bounds = range.getClientRects()[0];
  if (bounds && (bounds.top < 40 || bounds.bottom > innerHeight)) window.scrollBy(0, bounds.top - innerHeight / 2);
}

function draftPoint(node, offset) {
  const before = document.createRange();
  before.selectNodeContents(draft);
  before.setEnd(node, offset);
  const path = [];
  while (node !== draft) {
    path.unshift([...node.parentNode.childNodes].indexOf(node));
    node = node.parentNode;
  }
  return {path, offset, textOffset: before.toString().length};
}

function draftTextPoint(offset) {
  const walker = document.createTreeWalker(draft, NodeFilter.SHOW_TEXT);
  for (let node = walker.nextNode(); node; node = walker.nextNode()) {
    if (offset <= node.length) return [node, offset];
    offset -= node.length;
  }
  return [draft, draft.childNodes.length];
}

function draftPosition() {
  const position = window.getSelection();
  const range = position.rangeCount && draft.contains(position.anchorNode) && draft.contains(position.focusNode)
    ? position.getRangeAt(0) : selection;
  if (!range || !draft.contains(range.commonAncestorContainer)) return null;
  return {
    start: draftPoint(range.startContainer, range.startOffset),
    end: draftPoint(range.endContainer, range.endOffset),
  };
}

function restoreDraft(position, preventScroll = false) {
  draft.focus({preventScroll});
  const range = document.createRange();
  range.selectNodeContents(draft);
  range.collapse(false);
  if (position) {
    const resolve = ({path, offset, textOffset}) => {
      const node = path.reduce((parent, index) => parent?.childNodes[index], draft);
      if (node && offset <= (node.nodeType === Node.TEXT_NODE ? node.length : node.childNodes.length)
          && draftPoint(node, offset).textOffset === textOffset) return [node, offset];
      return draftTextPoint(textOffset);
    };
    range.setStart(...resolve(position.start));
    range.setEnd(...resolve(position.end));
  }
  const active = window.getSelection();
  active.removeAllRanges();
  active.addRange(range);
}

async function openCitation(citation) {
  if (!current) return;
  const origin = {noteId: current.note.id, draftPosition: draftPosition(), scroll: window.scrollY};
  if (!await openNote(citation.note_id, citation.paragraph_id, !citation.reply_id)) return;
  if (citation.reply_id) {
    if (!await clarifications.openSource(citation.reply_id, citation)) return;
    history.pushState(null, "", `#${new URLSearchParams({
      note: citation.note_id, paragraph: citation.paragraph_id, clarification: citation.reply_id,
    })}`);
  } else focusPassage(citation.paragraph_id, citation);
  citationReturn ??= origin;
  element("citation-return").hidden = false;
}

async function backToWriting() {
  if (!citationReturn) return;
  const origin = citationReturn;
  if (!await openNote(origin.noteId)) return;
  clarifications.close(false);
  if (new URLSearchParams(location.hash.slice(1)).has("clarification")) {
    history.pushState(null, "", `#note=${origin.noteId}`);
  }
  citationReturn = null;
  element("citation-return").hidden = true;
  restoreDraft(origin.draftPosition, true);
  window.scrollTo(0, origin.scroll);
  const bounds = draft.getBoundingClientRect();
  if (bounds.bottom <= 0 || bounds.top >= innerHeight) draft.scrollIntoView({block: "nearest"});
}

function citationPreview(citation) {
  const excerpt = document.createElement("details");
  excerpt.className = "citation";
  const title = document.createElement("summary");
  title.textContent = citation.reply_id ? `${citation.title} · Clarification reply` : citation.title;
  const date = document.createElement("time");
  date.dateTime = citation.created_at;
  date.textContent = dateFormat.format(new Date(citation.created_at));
  const quote = document.createElement("blockquote");
  quote.textContent = citation.text;
  const open = document.createElement("button");
  open.className = "outline";
  open.type = "button";
  open.textContent = "Open original";
  open.addEventListener("click", () => void openCitation(citation));
  const actions = document.createElement("div");
  actions.className = "citation-actions";
  actions.append(open);
  if (citation.claim_ids?.length) {
    const inspect = document.createElement("button");
    inspect.className = "outline inspect-claim";
    inspect.type = "button";
    inspect.textContent = citation.claim_ids.length === 1 ? "Inspect claim" : "Inspect claims";
    inspect.addEventListener("click", () => void inspectClaims(citation.claim_ids));
    actions.append(inspect);
  }
  excerpt.append(title, date, quote, actions);
  return excerpt;
}

function placeAnswer(answer, expanded = true) {
  const prior = element(`answer-${answer.id}`);
  const hadFocus = prior?.contains(document.activeElement);
  const block = document.createElement("details");
  block.className = "inline-answer";
  block.id = `answer-${answer.id}`;
  block.dataset.afterPosition = answer.after_position;
  block.open = prior?.open ?? expanded;
  const question = document.createElement("summary");
  question.textContent = answer.question;
  const reply = document.createElement("p");
  reply.className = "answer-text";
  block.append(question, reply);
  if (answer.status === "complete") {
    reply.textContent = answer.text;
    for (const citation of answer.citations) block.append(citationPreview(citation));
  } else if (pendingAnswers.has(answer.id)) {
    reply.textContent = "Looking through your diary…";
  } else {
    reply.textContent = answer.error || "This question is waiting for an answer.";
    const retry = document.createElement("button");
    retry.type = "button";
    retry.className = "outline";
    retry.textContent = "Retry asking";
    retry.addEventListener("click", () => void requestAnswer(current.note.id, answer));
    block.append(retry);
  }
  if (prior && Number(prior.dataset.afterPosition) === answer.after_position) {
    prior.replaceWith(block);
    if (hadFocus) question.focus({preventScroll: true});
    return;
  }
  prior?.remove();
  const log = element("paragraphs");
  const next = [...log.children].find((item) => item.dataset.position
    ? Number(item.dataset.position) > answer.after_position
    : Number(item.dataset.afterPosition) > answer.after_position);
  log.insertBefore(block, next ?? null);
  if (hadFocus) question.focus({preventScroll: true});
}

async function requestAnswer(noteId, exchange) {
  if (pendingAnswers.has(exchange.id)) return;
  pendingAnswers.add(exchange.id);
  placeAnswer(exchange);
  const status = element("memory-status");
  status.textContent = "Looking through your diary.";
  let answer;
  try {
    answer = await api(`/api/notes/${noteId}/answers`, "POST", {id: exchange.id, question: exchange.question});
  } catch (error) {
    answer = {...exchange, status: "error", error: error.message || "The answer could not be saved."};
  } finally {
    pendingAnswers.delete(exchange.id);
  }
  if (current?.note.id === noteId) {
    const index = current.note.answers.findIndex((item) => item.id === answer.id);
    if (index >= 0) current.note.answers[index] = answer;
    else current.note.answers.push(answer);
    placeAnswer(answer);
    status.textContent = answer.status === "complete" ? "Memory answered your question." : "Memory could not answer.";
  }
}

function showMemoryDialog(question = "", marker = null) {
  if (!current || memoryDialog.open || searchDialog.open || createDialog.open || navigating || committing) return;
  promptPosition = draftPosition();
  promptMarker = marker;
  memoryQuestion.value = question;
  memoryDialog.showModal();
  memoryQuestion.focus();
}

function closeMemoryDialog() {
  memoryDialog.close();
  restoreDraft(promptPosition);
  promptMarker = null;
  promptPosition = null;
}

function detectMemoryMarker(event) {
  if (event.isComposing || !current || navigating || committing || memoryDialog.open) return;
  const position = window.getSelection();
  if (!position.isCollapsed || !draft.contains(position.anchorNode)) return;
  const before = document.createRange();
  before.selectNodeContents(draft);
  before.setEnd(position.anchorNode, position.anchorOffset);
  const text = before.toString();
  const match = /(?:^|\s)(@llm\s+((?:(?!@llm)[\s\S])+?)\s*@llm)$/i.exec(text);
  if (!match?.[2].trim()) return;
  before.setStart(...draftTextPoint(text.length - match[1].length));
  showMemoryDialog(match[2].trim(), before);
}

function confirmMemory(event) {
  event.preventDefault();
  const question = memoryQuestion.value.trim();
  if (!question || !current) return;
  if (promptMarker) {
    promptMarker.deleteContents();
    promptMarker.collapse(true);
    const point = draftPoint(promptMarker.startContainer, promptMarker.startOffset);
    promptPosition = {start: point, end: point};
    onDraftInput();
  }
  const note = current.note;
  const exchange = {
    id: [...crypto.getRandomValues(new Uint8Array(16))].map((byte) => byte.toString(16).padStart(2, "0")).join(""),
    question, after_position: note.paragraphs.at(-1)?.position ?? 0, status: "pending",
  };
  note.answers.push(exchange);
  closeMemoryDialog();
  void requestAnswer(note.id, exchange);
}

async function openNote(id, paragraphId = null, useHistory = true) {
  if (navigating || committing) return false;
  if (id === current?.note.id) {
    if (narrowScreen.matches) setNavigation(false);
    if (!searchDialog.open) focusPassage(paragraphId);
    return true;
  }
  navigating = true;
  updateEditorControls();
  showError();
  try {
    if (!await saveDraft()) return false;
    showNote(await api(`/api/notes/${id}`));
    if (useHistory) history.pushState(null, "", `#note=${id}`);
    if (narrowScreen.matches) setNavigation(false);
    return true;
  } catch (error) {
    showError(error.message || "The note could not be opened.");
    return false;
  } finally {
    navigating = false;
    updateEditorControls();
    if (id === current?.note.id && !searchDialog.open) focusPassage(paragraphId);
  }
}

async function finishParagraph() {
  const state = current;
  if (!state || committing || navigating || !paragraphHasText()) return;
  clearTimeout(saveTimer);
  const html = draft.innerHTML;
  committing = true;
  updateEditorControls();
  try {
    if (state.saving && !await state.saving) return;
    if (!state.pendingCommit) {
      state.pendingCommit = [...crypto.getRandomValues(new Uint8Array(16))]
        .map((byte) => byte.toString(16).padStart(2, "0")).join("");
    }
    state.attempt = html;
    recordDraft(state);
    setStatus("Finishing paragraph…");
    const paragraph = await api(`/api/notes/${state.note.id}/paragraphs`, "POST", {
      id: state.pendingCommit, html, revision: state.note.revision,
    });
    state.note.revision = paragraph.revision;
    state.note.paragraphs.push(paragraph);
    state.note.draft = "";
    state.savedHtml = "";
    state.attempt = null;
    state.pendingCommit = null;
    element("paragraphs").append(renderParagraph(paragraph));
    void clarifications.refresh();
    draft.replaceChildren();
    selection = null;
    recordDraft(state);
    setStatus("Saved");
  } catch (error) {
    setStatus(error.message || "The paragraph could not be finished.", true);
  } finally {
    committing = false;
    updateEditorControls();
    draft.focus();
  }
}

function updateFormatting() {
  const range = window.getSelection();
  if (range.rangeCount && draft.contains(range.anchorNode) && draft.contains(range.focusNode)) {
    selection = range.getRangeAt(0).cloneRange();
    for (const button of formatting) {
      button.setAttribute("aria-pressed", String(document.queryCommandState(button.dataset.format)));
    }
  }
}

function formatDraft(command) {
  draft.focus();
  if (selection && draft.contains(selection.commonAncestorContainer)) {
    const range = window.getSelection();
    range.removeAllRanges();
    range.addRange(selection);
  }
  document.execCommand(command);
  updateFormatting();
}

function showCreateDialog() {
  if (memoryDialog.open || searchDialog.open || createDialog.open || navigating || committing) return;
  element("create-form").reset();
  element("create-folder-input").value = current?.note.folder ?? "Diary";
  element("create-error").hidden = true;
  createDialog.showModal();
}

async function createNote(event) {
  event.preventDefault();
  const submit = element("create-note");
  const error = element("create-error");
  submit.disabled = true;
  error.hidden = true;
  try {
    if (!await saveDraft()) throw new Error("Save your open draft before creating a new note.");
    const note = await api("/api/notes", "POST", {
      title: element("create-title-input").value,
      folder: element("create-folder-input").value,
    });
    notes.push(note);
    notes.sort((a, b) => a.folder.localeCompare(b.folder) || a.title.localeCompare(b.title));
    createDialog.close();
    showNote(note);
    history.pushState(null, "", `#note=${note.id}`);
    if (narrowScreen.matches) setNavigation(false);
    updateEditorControls();
    draft.focus();
  } catch (failure) {
    error.textContent = failure.message || "The note could not be created.";
    error.hidden = false;
  } finally {
    submit.disabled = false;
  }
}

function searchMessage(message = "") {
  const status = element("search-status");
  status.textContent = message;
  status.hidden = !message;
}

async function showSearchResults(query, request) {
  try {
    const matches = await api(`/api/search?q=${encodeURIComponent(query)}`);
    if (request !== searchRequest || !searchDialog.open) return;
    searchMessage(matches.length ? "" : query ? "No matching notes." : "No recently opened notes.");
    for (const match of matches) {
      const item = document.createElement("li");
      const button = document.createElement("button");
      button.type = "button";
      button.className = "search-result";
      const date = dateFormat.format(new Date(match.created_at));
      for (const [part, text] of [["title", match.title], ["path", match.folder], ["date", date], ["excerpt", match.excerpt]]) {
        if (!text) continue;
        const span = document.createElement("span");
        span.className = `result-${part}`;
        span.textContent = text;
        button.append(span);
      }
      button.addEventListener("click", async () => {
        if (await openNote(match.id, match.paragraph_id)) {
          searchDialog.close();
          focusPassage(match.paragraph_id);
        } else searchMessage("The note could not be opened. Check the current note's save status.");
      });
      item.append(button);
      searchResults.append(item);
    }
  } catch (error) {
    if (request === searchRequest) searchMessage(error.message || "Search is unavailable.");
  }
}

function updateSearch() {
  clearTimeout(searchTimer);
  const query = searchInput.value.trim();
  const request = ++searchRequest;
  searchResults.replaceChildren();
  element("search-results-label").textContent = query ? "Search results" : "Recently opened";
  searchMessage();
  searchTimer = setTimeout(() => showSearchResults(query, request), query ? 120 : 0);
}

function showSearchDialog() {
  if (document.querySelector("dialog[open]") || committing || navigating) return;
  searchInput.value = "";
  searchDialog.showModal();
  searchInput.focus();
  updateSearch();
}

async function openLocation() {
  const query = new URLSearchParams(location.hash.slice(1));
  const id = query.get("note");
  if (!id || !await openNote(id, query.get("paragraph"), false)) return;
  const replyId = query.get("clarification");
  if (replyId) await clarifications.openSource(replyId);
}

navigationToggle.addEventListener("click", () => setNavigation(navigation.hidden));
narrowScreen.addEventListener("change", () => setNavigation(!narrowScreen.matches));
tree.addEventListener("keydown", treeKey);
tree.addEventListener("click", (event) => {
  const item = event.target.closest(".tree-label")?.parentElement;
  if (!item) return;
  focusTreeItem(item);
  activateTreeItem(item);
});
element("new-note").addEventListener("click", showCreateDialog);
element("empty-new-note").addEventListener("click", showCreateDialog);
element("cancel-create").addEventListener("click", () => createDialog.close());
element("create-form").addEventListener("submit", createNote);
element("search-notes").addEventListener("click", showSearchDialog);
element("close-search").addEventListener("click", () => searchDialog.close());
searchInput.addEventListener("input", updateSearch);
searchDialog.addEventListener("keydown", (event) => {
  const buttons = [...searchResults.querySelectorAll("button")];
  const index = buttons.indexOf(event.target);
  if (event.key === "ArrowDown" || (event.key === "ArrowUp" && index >= 0)) {
    event.preventDefault();
    if (event.key === "ArrowDown") buttons[index + 1]?.focus();
    else (buttons[index - 1] ?? searchInput).focus();
  } else if (event.key === "Enter" && event.target === searchInput) {
    event.preventDefault();
    buttons[0]?.click();
  }
});
document.addEventListener("keydown", (event) => {
  if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "k") {
    event.preventDefault();
    showSearchDialog();
  } else if (event.key === "Escape" && narrowScreen.matches && navigation.contains(document.activeElement)
    && !createDialog.open && !searchDialog.open) {
    setNavigation(false);
    navigationToggle.focus();
  }
});
finishButton.addEventListener("click", finishParagraph);
askButton.addEventListener("click", () => showMemoryDialog());
element("memory-form").addEventListener("submit", confirmMemory);
element("cancel-memory").addEventListener("click", closeMemoryDialog);
element("back-to-writing").addEventListener("click", backToWriting);
memoryDialog.addEventListener("cancel", (event) => {
  event.preventDefault();
  closeMemoryDialog();
});
retryButton.addEventListener("click", () => current?.pendingCommit ? finishParagraph() : saveDraft());
draft.addEventListener("input", onDraftInput);
draft.addEventListener("input", detectMemoryMarker);
draft.addEventListener("compositionend", detectMemoryMarker);
draft.addEventListener("keydown", (event) => {
  if (event.key === "Enter" && !event.shiftKey && !event.isComposing && event.keyCode !== 229) {
    event.preventDefault();
    finishParagraph();
  }
});
draft.addEventListener("beforeinput", (event) => {
  if (event.inputType === "insertParagraph" && !event.isComposing) {
    event.preventDefault();
    finishParagraph();
  }
});
draft.addEventListener("paste", (event) => {
  event.preventDefault();
  document.execCommand("insertText", false, event.clipboardData.getData("text/plain"));
});
draft.addEventListener("drop", (event) => event.preventDefault());
document.addEventListener("selectionchange", updateFormatting);
for (const button of formatting) {
  button.addEventListener("pointerdown", (event) => event.preventDefault());
  button.addEventListener("click", () => formatDraft(button.dataset.format));
}
window.addEventListener("pagehide", () => { void saveDraft(); });
window.addEventListener("hashchange", () => {
  clarifications.close(false);
  void openLocation();
});

setNavigation(!narrowScreen.matches);
try {
  notes = await api("/api/notes");
  renderTree();
  await openLocation();
} catch (error) {
  showError(error.message || "The diary could not be opened.");
}
