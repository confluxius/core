// Sets the theme before the first paint, so a dark choice does not flash white. This is a file
// of its own because the content security policy allows no inline script.
(function () {
  try {
    var choice = localStorage.getItem("confluxius.theme");
    if (choice === "light" || choice === "dark") {
      document.documentElement.setAttribute("data-theme", choice);
    }
  } catch (error) {
    // storage not usable: stay on automatic
  }
})();
