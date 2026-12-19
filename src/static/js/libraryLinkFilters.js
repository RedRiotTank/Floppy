// Restore the last library filters before navigation starts, avoiding a full
// second page load after clicking a sidebar media-type link.
(function () {
  "use strict";
  if (window.__floppyLibraryLinkFiltersBound) return;
  window.__floppyLibraryLinkFiltersBound = true;

  function savedQuery(path) {
    try {
      const url = new URL(path || "", window.location.origin);
      if (url.origin !== window.location.origin) return "";
      const match = url.pathname.match(/\/medialist\/([^/]+)\/?$/);
      if (!match || url.search) return "";
      const userId = document.querySelector('meta[name="floppy-user-id"]')?.content || "";
      if (!userId) return "";
      const mediaType = decodeURIComponent(match[1]);
      return window.localStorage.getItem(`yamtrack.media.filters.${userId}.${mediaType}`) || "";
    } catch (error) {
      return "";
    }
  }

  document.addEventListener("click", function (event) {
    if (event.defaultPrevented || event.button !== 0 || event.metaKey
        || event.ctrlKey || event.shiftKey || event.altKey) return;
    const anchor = event.target?.closest?.("a[href]");
    if (!anchor || anchor.hasAttribute("download")
        || (anchor.target && anchor.target !== "_self")) return;
    const query = savedQuery(anchor.href);
    if (!query) return;
    const url = new URL(anchor.href, window.location.origin);
    anchor.setAttribute("href", `${url.pathname}?${query}${url.hash || ""}`);
  }, true);

  document.addEventListener("htmx:configRequest", function (event) {
    const detail = event.detail || {};
    if (String(detail.verb || "").toLowerCase() !== "get") return;
    const query = savedQuery(detail.path);
    if (!query) return;
    const url = new URL(detail.path || "", window.location.origin);
    detail.path = `${url.pathname}?${query}${url.hash || ""}`;
  });
})();
