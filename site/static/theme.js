// Light/dark switch, styled after traviszane.com. Follows the system setting until the visitor
// picks one; the choice is kept in localStorage on this device only. No tracking, no other scripts.
(function () {
  var root = document.documentElement, key = "eyesonai-theme";
  var media = window.matchMedia ? matchMedia("(prefers-color-scheme: dark)") : null;
  function stored() { try { return localStorage.getItem(key); } catch (e) { return null; } }
  function current() { return root.dataset.theme || (media && media.matches ? "dark" : "light"); }
  var saved = stored();
  if (saved === "light" || saved === "dark") root.dataset.theme = saved;
  function sync() {
    var on = current();
    document.querySelectorAll("[data-theme-choice]").forEach(function (b) {
      b.setAttribute("aria-pressed", b.dataset.themeChoice === on ? "true" : "false");
    });
  }
  document.addEventListener("DOMContentLoaded", function () {
    sync();
    document.querySelectorAll("[data-theme-choice]").forEach(function (b) {
      b.addEventListener("click", function () {
        root.dataset.theme = b.dataset.themeChoice;
        try { localStorage.setItem(key, root.dataset.theme); } catch (e) {}
        sync();
      });
    });
    if (media && media.addEventListener) media.addEventListener("change", sync);
  });
})();
