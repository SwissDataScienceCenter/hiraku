// Apply the saved appearance before the first render to avoid a light/dark flash.
(function () {
  var choice = "system";
  try {
    choice = localStorage.getItem("hiraku-studio-theme") || "system";
  } catch {}
  if (choice !== "light" && choice !== "dark" && choice !== "system") choice = "system";
  var dark = choice === "dark" || (choice === "system" && window.matchMedia("(prefers-color-scheme: dark)").matches);
  if (dark) document.documentElement.classList.add("dark");
})();
