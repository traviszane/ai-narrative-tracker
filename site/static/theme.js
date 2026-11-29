// Light/dark toggle. Follows the system setting until the visitor picks one; the choice is kept
// in localStorage on this device only. No tracking, no other scripts.
(function () {
  var root = document.documentElement, key = "eyesonai-theme";
  function stored() { try { return localStorage.getItem(key); } catch (e) { return null; } }
  function current() {
    return root.dataset.theme || (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light");
  }
  var saved = stored();
  if (saved === "light" || saved === "dark") root.dataset.theme = saved;
  document.addEventListener("DOMContentLoaded", function () {
    var btn = document.getElementById("theme-toggle");
    if (!btn) return;
    function label() {
      var next = current() === "dark" ? "light" : "dark";
      btn.setAttribute("aria-label", "Switch to " + next + " mode");
      btn.querySelector("span").textContent = next === "dark" ? "Dark" : "Light";
    }
    label();
    btn.addEventListener("click", function () {
      root.dataset.theme = current() === "dark" ? "light" : "dark";
      try { localStorage.setItem(key, root.dataset.theme); } catch (e) {}
      label();
    });
  });
})();
