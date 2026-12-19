// Ask before marking one entry watched/owned when earlier entries are missing.
// The server preview endpoint decides what counts as "previous" for episodes,
// manga volumes, comic issues and editorial collection deliveries.
(function () {
  "use strict";

  if (window.__floppyPreviousEntriesBound) return;
  window.__floppyPreviousEntriesBound = true;

  const RELEVANT = /(?:^|\/)(episode_toggle|episode_save|toggle_manga_volume|toggle_comic_issue_ownership|manga\/volume|comics\/issue\/ownership)\/?$/;
  let activePrompt = null;

  function basePath() {
    const meta = document.querySelector('meta[name="floppy-base-path"]');
    const value = (meta && meta.getAttribute("content") || "").trim().replace(/\/+$/, "");
    if (!value || value === "/") return "";
    return value.startsWith("/") ? value : "/" + value;
  }

  function csrfToken() {
    const formToken = document.querySelector("input[name=csrfmiddlewaretoken]")?.value || "";
    if (formToken) return formToken;
    const match = document.cookie.match(/(?:^|; )csrftoken=([^;]*)/);
    return match ? decodeURIComponent(match[1]) : "";
  }

  function pathOf(value) {
    try {
      return new URL(value || "", window.location.href).pathname;
    } catch (error) {
      return String(value || "");
    }
  }

  function relevantEndpoint(path, verb) {
    if (!["post", "put", "patch"].includes(String(verb || "").toLowerCase())) return false;
    return RELEVANT.test(pathOf(path));
  }

  function collectFormValues(form) {
    const values = {};
    if (!form) return values;
    new FormData(form).forEach((value, key) => {
      if (typeof value === "string") values[key] = value;
    });
    return values;
  }

  function parseVals(raw) {
    if (!raw) return {};
    try {
      const parsed = JSON.parse(raw);
      return parsed && typeof parsed === "object" ? parsed : {};
    } catch (error) {
      return {};
    }
  }

  function collectHtmxValues(elt, verb) {
    const values = {};
    const form = elt.tagName === "FORM" ? elt : elt.closest("form");
    Object.assign(values, collectFormValues(form));
    // hx-vals inherit down the tree; merge ancestors from outer to inner.
    const chain = [];
    let node = elt;
    while (node && node !== document.body) {
      chain.unshift(node);
      node = node.parentElement;
    }
    for (const item of chain) {
      Object.assign(values, parseVals(item.getAttribute("data-hx-vals") || item.getAttribute("hx-vals")));
    }
    if (window.htmx && typeof window.htmx.values === "function") {
      try {
        const htmxValues = window.htmx.values(elt, verb || "post");
        if (htmxValues) {
          for (const key of Object.keys(htmxValues)) {
            const val = htmxValues[key];
            values[key] = Array.isArray(val) ? val[val.length - 1] : (val == null ? "" : String(val));
          }
        }
      } catch (error) {
        /* DOM collection above already carries the tracking fields. */
      }
    }
    return values;
  }

  function buildModal() {
    const overlay = document.createElement("div");
    overlay.id = "floppy-previous-entry-modal";
    overlay.setAttribute("role", "presentation");
    overlay.style.cssText = [
      "position:fixed", "inset:0", "z-index:10000", "display:none",
      "align-items:center", "justify-content:center", "padding:16px",
      "background:rgba(0,0,0,0.6)",
    ].join(";");
    const card = document.createElement("div");
    card.setAttribute("role", "dialog");
    card.setAttribute("aria-modal", "true");
    card.setAttribute("aria-labelledby", "floppy-previous-entry-title");
    card.style.cssText = [
      "width:min(440px,100%)", "border-radius:14px", "padding:22px",
      "background:var(--color-surface,#27272a)",
      "border:1px solid var(--color-surface-border,#3f3f46)",
      "color:var(--color-text,#fafafa)",
      "box-shadow:0 24px 64px rgba(0,0,0,0.45)",
      "font-family:inherit",
    ].join(";");
    const title = document.createElement("h2");
    title.id = "floppy-previous-entry-title";
    title.textContent = "Mark earlier entries";
    title.style.cssText = "margin:0 0 10px;font-size:1.15rem;font-weight:700;line-height:1.3;";
    const message = document.createElement("p");
    message.style.cssText = "margin:0 0 20px;font-size:0.925rem;line-height:1.5;color:var(--color-text-secondary,#d4d4d8);";
    const actions = document.createElement("div");
    actions.style.cssText = "display:flex;flex-wrap:wrap;justify-content:flex-end;gap:10px;";
    const only = document.createElement("button");
    only.type = "button";
    only.style.cssText = [
      "border-radius:8px", "padding:9px 14px", "font-size:0.9rem", "font-weight:600",
      "cursor:pointer", "background:var(--color-surface-strong,#3f3f46)",
      "border:1px solid var(--color-surface-border,#52525b)",
      "color:var(--color-text,#fafafa)",
    ].join(";");
    const all = document.createElement("button");
    all.type = "button";
    all.style.cssText = [
      "border-radius:8px", "padding:9px 14px", "font-size:0.9rem", "font-weight:600",
      "cursor:pointer", "background:#4f46e5", "border:1px solid #4f46e5", "color:#fff",
    ].join(";");
    actions.append(only, all);
    card.append(title, message, actions);
    overlay.append(card);
    document.body.append(overlay);
    return { overlay, card, message, only, all };
  }

  function showPrompt(preview) {
    if (activePrompt) {
      activePrompt.resolve(null);
      activePrompt = null;
    }
    const modal = buildModal();
    modal.message.textContent = preview.message || "Do you want to mark all earlier entries too?";
    modal.only.textContent = preview.only_label || "No, only this one";
    modal.all.textContent = preview.confirm_label || "Yes, mark earlier entries";
    modal.overlay.style.display = "flex";
    return new Promise(resolve => {
      let settled = false;
      const finish = value => {
        if (settled) return;
        settled = true;
        document.removeEventListener("keydown", onKey);
        modal.card.removeEventListener("keydown", trap);
        modal.overlay.removeEventListener("mousedown", onBackdrop);
        modal.overlay.remove();
        activePrompt = null;
        resolve(value);
      };
      const onKey = event => {
        if (event.key === "Escape") finish(null);
      };
      const trap = event => {
        if (event.key !== "Tab") return;
        const buttons = [modal.only, modal.all];
        const current = buttons.indexOf(document.activeElement);
        if (event.shiftKey && current <= 0) {
          event.preventDefault();
          modal.all.focus();
        } else if (!event.shiftKey && current === buttons.length - 1) {
          event.preventDefault();
          modal.only.focus();
        }
      };
      const onBackdrop = event => {
        if (event.target === modal.overlay) finish(null);
      };
      modal.only.addEventListener("click", () => finish("only"));
      modal.all.addEventListener("click", () => finish("all"));
      modal.overlay.addEventListener("mousedown", onBackdrop);
      document.addEventListener("keydown", onKey);
      modal.card.addEventListener("keydown", trap);
      activePrompt = { resolve: finish };
      modal.all.focus();
    });
  }

  async function previewFor(endpoint, params) {
    const body = new URLSearchParams();
    body.set("endpoint", pathOf(endpoint));
    for (const [key, value] of Object.entries(params || {})) {
      if (value === undefined || value === null) continue;
      body.set(key, String(value));
    }
    try {
      const response = await fetch(basePath() + "/tracking/previous/preview/", {
        method: "POST",
        credentials: "same-origin",
        headers: {
          "Content-Type": "application/x-www-form-urlencoded",
          "X-CSRFToken": csrfToken(),
          "Accept": "application/json",
        },
        body,
      });
      if (!response.ok) return null;
      return await response.json();
    } catch (error) {
      return null;
    }
  }

  async function askForChoice(endpoint, params) {
    const preview = await previewFor(endpoint, params);
    if (!preview || !preview.needs_prompt) return "proceed";
    const choice = await showPrompt(preview);
    if (!choice) return null;
    return choice;
  }

  document.addEventListener("htmx:confirm", function (event) {
    const detail = event.detail || {};
    const elt = detail.elt;
    if (!elt || !relevantEndpoint(detail.path, detail.verb)) return;
    if (detail.etc && detail.etc.values && detail.etc.values.previous_choice) return;
    if (elt.dataset && elt.dataset.previousConfirmed === "1") {
      delete elt.dataset.previousConfirmed;
      return;
    }
    event.preventDefault();
    if (elt.dataset.previousBusy === "1") return;
    elt.dataset.previousBusy = "1";
    const params = collectHtmxValues(elt, detail.verb);
    askForChoice(detail.path, params).then(choice => {
      delete elt.dataset.previousBusy;
      if (!choice) return;
      if (choice !== "proceed") {
        detail.etc = detail.etc || {};
        detail.etc.values = { ...(detail.etc.values || {}), previous_choice: choice };
      }
      detail.issueRequest(true);
    }).catch(error => {
      delete elt.dataset.previousBusy;
      detail.issueRequest(true);
    });
  });

  // Plain POST forms (no htmx enhancement) still ask before submitting.
  document.addEventListener("submit", function (event) {
    const form = event.target;
    if (!form || form.tagName !== "FORM") return;
    if (form.dataset.previousBypass === "1") {
      delete form.dataset.previousBypass;
      return;
    }
    if (form.hasAttribute("hx-post") || form.closest("[hx-post]")) return;
    const action = form.getAttribute("action") || window.location.href;
    if (!relevantEndpoint(action, form.getAttribute("method") || "post")) return;
    event.preventDefault();
    event.stopImmediatePropagation();
    const submitter = event.submitter || null;
    const params = collectFormValues(form);
    askForChoice(action, params).then(choice => {
      if (!choice) return;
      if (choice !== "proceed") {
        let hidden = form.querySelector("input[name=previous_choice]");
        if (!hidden) {
          hidden = document.createElement("input");
          hidden.type = "hidden";
          hidden.name = "previous_choice";
          form.append(hidden);
        }
        hidden.value = choice;
      }
      form.dataset.previousBypass = "1";
      if (typeof form.requestSubmit === "function") form.requestSubmit(submitter);
      else form.submit();
    }).catch(() => {
      form.dataset.previousBypass = "1";
      if (typeof form.requestSubmit === "function") form.requestSubmit(submitter);
      else form.submit();
    });
  }, true);
})();
