const element = id => document.getElementById(id);
const label = value => value.replaceAll("_", " ");
const claimPath = id => `/api/claims/${encodeURIComponent(id)}`;
const dateKinds = ["join", "leave", "start", "end", "event", "observed"];

function node(tag, text = "") {
  const result = document.createElement(tag);
  result.textContent = text;
  return result;
}

function button(text, action) {
  const result = node("button", text);
  result.type = "button";
  result.className = "outline";
  result.addEventListener("click", action);
  return result;
}

function showDate(date) {
  if (date.from && date.to && date.from !== date.to) return `${date.original} (${date.from} to ${date.to})`;
  if (date.from || date.to) return `${date.original} (${date.from || date.to})`;
  return date.original;
}

export function createClaimInspector(api, openCitation) {
  const dialog = element("claim-dialog");
  const details = element("claim-details");
  const form = element("claim-form");
  const status = element("claim-status");
  const chooser = element("claim-choice");
  const error = element("claim-error");
  const save = element("save-claim");
  const dateFields = element("claim-date-fields");
  const dateKind = element("claim-date-kind");
  let selected;
  let request = 0;
  let correction;

  function showClaim(claim, message = "") {
    selected = claim;
    chooser.querySelector("[data-related]")?.remove();
    const option = [...chooser.options].find(item => item.value === claim.id);
    if (option) option.textContent = `${claim.subject} · ${label(claim.relationship)} · ${claim.object}`;
    else {
      const related = new Option("Related claim", claim.id);
      related.dataset.related = "";
      chooser.append(related);
    }
    chooser.value = claim.id;
    status.textContent = message;
    form.hidden = true;
    details.hidden = false;
    const state = !claim.eligible ? "Replaced by a correction"
      : claim.superseded_by ? "Historical relationship state" : "Current claim";
    const metadata = node("dl");
    const entries = [
      ["Status", state], ["Subject", claim.subject], ["Relationship", label(claim.relationship)],
      ["Object", claim.object], ["Attribution", claim.attribution], ["Occasion", claim.occasion],
      ["Submitted to memory", claim.submitted_at],
    ];
    for (const [name, value] of entries) metadata.append(node("dt", name), node("dd", value || "Unspecified"));
    details.replaceChildren(node("h3", claim.description), metadata, node("h3", "Relationship dates"));
    const dates = node("dl");
    for (const [kind, date] of Object.entries(claim.dates ?? {})) {
      dates.append(node("dt", label(kind)), node("dd", showDate(date)));
    }
    details.append(dates.children.length ? dates : node("p", "No relationship dates recorded."));
    details.append(node("h3", "Evidence"));
    for (const source of claim.evidence) {
      const card = node("div");
      card.className = "claim-source";
      if (source.title) card.append(node("p", source.title));
      card.append(node("blockquote", source.text));
      if (source.created_at) card.append(button("Open original", () => {
        dialog.close();
        void openCitation(source);
      }));
      details.append(card);
    }
    const actions = node("div");
    actions.className = "claim-actions";
    for (const [key, title] of [
      ["corrected_by", "View replacement"], ["corrected_from", "Previous interpretation"],
      ["supersedes", "Earlier relationship state"], ["superseded_by", "Later relationship state"],
    ]) {
      if (claim[key]) actions.append(button(title, () => void loadClaim(claim[key])));
    }
    if (claim.eligible) actions.append(button("Correct claim", editClaim));
    details.append(actions);
  }

  async function loadClaim(id, focusClose = true) {
    const version = ++request;
    details.hidden = true;
    form.hidden = true;
    status.textContent = "Loading claim…";
    if (focusClose) element("close-claim").focus({preventScroll: true});
    try {
      const claim = await api(claimPath(id));
      if (dialog.open && request === version) showClaim(claim);
    } catch (failure) {
      if (dialog.open && request === version) status.textContent = failure.message || "The claim could not be loaded.";
    }
  }

  function addDate(kind, prior = {}) {
    const field = node("fieldset");
    field.className = "claim-date";
    field.dataset.kind = kind;
    field.append(node("legend", label(kind)));
    for (const [key, name] of [["original", "Original wording"], ["from", "From"], ["to", "To"]]) {
      const control = node("input");
      control.name = key;
      control.type = key === "original" ? "text" : "date";
      control.value = prior[key] ?? "";
      control.required = key === "original";
      control.maxLength = 400;
      const fieldLabel = node("label", name);
      fieldLabel.append(control);
      field.append(fieldLabel);
    }
    field.append(button("Remove date", () => {
      field.remove();
      refreshDateKinds();
      dateKind.focus();
    }));
    dateFields.append(field);
    refreshDateKinds();
    return field;
  }

  function refreshDateKinds() {
    const used = new Set([...dateFields.children].map(field => field.dataset.kind));
    dateKind.replaceChildren(...dateKinds.filter(kind => !used.has(kind)).map(kind => new Option(label(kind), kind)));
    element("add-claim-date").disabled = !dateKind.options.length;
  }

  function editClaim() {
    status.textContent = "";
    error.hidden = true;
    correction = undefined;
    details.hidden = true;
    form.hidden = false;
    for (const key of ["description", "attribution", "occasion"]) element(`claim-${key}`).value = selected[key] ?? "";
    const relationships = [...new Set([selected.relationship, ...selected.relationship_types])];
    element("claim-relationship").replaceChildren(...relationships.map(type => new Option(label(type), type)));
    for (const endpoint of ["subject", "object"]) {
      element(`claim-${endpoint}-search`).value = "";
      element(`claim-${endpoint}`).replaceChildren(new Option(selected[endpoint], selected[`${endpoint}_id`]));
    }
    dateFields.replaceChildren();
    refreshDateKinds();
    for (const [kind, date] of Object.entries(selected.dates ?? {})) addDate(kind, date);
    element("claim-description").focus();
  }

  for (const endpoint of ["subject", "object"]) {
    const input = element(`claim-${endpoint}-search`);
    const options = element(`claim-${endpoint}`);
    let timer;
    input.addEventListener("input", () => {
      clearTimeout(timer);
      const query = input.value.trim();
      const version = request;
      if (!query) return;
      timer = setTimeout(async () => {
        try {
          const matches = await api(`/api/claim-entities?q=${encodeURIComponent(query)}`);
          if (!dialog.open || form.hidden || request !== version || query !== input.value.trim()) return;
          const current = options.selectedOptions[0];
          options.replaceChildren(current);
          for (const entity of matches) {
            if (entity.id === current.value) continue;
            const context = entity.labels?.join(", ");
            options.append(new Option(context ? `${entity.name} · ${context}` : entity.name, entity.id));
          }
          status.textContent = matches.length ? "Choose an entity from the search results." : "No matching entities.";
        } catch (failure) {
          if (dialog.open && !form.hidden && request === version && query === input.value.trim()) {
            status.textContent = failure.message || "Entity search is unavailable.";
          }
        }
      }, 150);
    });
  }

  form.addEventListener("submit", async event => {
    event.preventDefault();
    if (save.disabled) return;
    error.hidden = true;
    const original = selected;
    const fields = {
      description: element("claim-description").value.trim(),
      relationship: element("claim-relationship").value,
      attribution: element("claim-attribution").value.trim() || null,
      occasion: element("claim-occasion").value.trim() || null,
      subject_id: element("claim-subject").value,
      object_id: element("claim-object").value,
    };
    const changes = Object.fromEntries(Object.entries(fields).filter(([key, value]) => value !== (original[key] ?? null)));
    const dates = {};
    for (const field of dateFields.children) {
      const prior = original.dates?.[field.dataset.kind] ?? {};
      const date = {...prior};
      for (const input of field.querySelectorAll("input")) {
        if (input.value.trim()) date[input.name] = input.value.trim();
        else delete date[input.name];
      }
      dates[field.dataset.kind] = date;
    }
    if (JSON.stringify(dates) !== JSON.stringify(original.dates ?? {})) changes.dates = dates;
    const body = JSON.stringify(changes);
    if (correction?.body !== body) correction = {
      id: [...crypto.getRandomValues(new Uint8Array(16))].map(byte => byte.toString(16).padStart(2, "0")).join(""),
      body,
    };
    const version = request;
    save.disabled = true;
    try {
      const replacement = await api(`${claimPath(original.id)}/corrections`, "POST", {id: correction.id, changes});
      if (dialog.open && request === version) {
        showClaim(replacement, "Correction saved. Future answers can use this claim.");
        element("close-claim").focus();
      }
    } catch (failure) {
      if (dialog.open && request === version) {
        error.textContent = failure.message || "The correction could not be saved.";
        error.hidden = false;
      }
    } finally {
      save.disabled = false;
    }
  });
  element("add-claim-date").addEventListener("click", () => addDate(dateKind.value).querySelector("input").focus());
  element("cancel-claim").addEventListener("click", () => {
    showClaim(selected);
    details.querySelector(".claim-actions button:last-child")?.focus();
  });
  element("close-claim").addEventListener("click", () => dialog.close());
  chooser.addEventListener("change", () => void loadClaim(chooser.value, false));

  return async function inspectClaims(ids) {
    chooser.replaceChildren(...ids.map((id, index) => new Option(`Claim ${index + 1}`, id)));
    element("claim-choice-label").hidden = ids.length < 2;
    dialog.showModal();
    await loadClaim(ids[0]);
  };
}
