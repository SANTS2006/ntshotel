// Applied before the page is drawn, so a dark-mode visitor never sees a white flash. A file, not an inline script,
// because the content security policy allows only scripts from this site.
(function () {
  var chosen = null;
  try { chosen = localStorage.getItem("hh.theme"); } catch (e) {}
  var dark = chosen ? chosen === "dark" : !!(window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches);
  document.documentElement.classList.toggle("dark", dark);
})();
