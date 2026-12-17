/* Stamp: the button that copies the sentence to give to an agent. Nothing else runs here. */
(function () {
  "use strict";
  var button = document.getElementById("copy-prompt");
  var source = document.getElementById("prompt-text");
  if (!button || !source || !navigator.clipboard || !navigator.clipboard.writeText) return;
  button.hidden = false;
  var label = button.textContent;
  button.addEventListener("click", function () {
    navigator.clipboard.writeText(source.textContent.trim()).then(function () {
      button.textContent = button.dataset.done || label;
      setTimeout(function () { button.textContent = label; }, 1500);
    }).catch(function () {});
  });
})();
