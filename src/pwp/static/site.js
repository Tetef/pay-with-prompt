document.querySelectorAll("[data-copy]").forEach(function (b) {
  b.addEventListener("click", function () {
    var box = b.closest(".code");
    var all = box.querySelectorAll("pre");
    var pre = all[+box.getAttribute("data-i") || 0] || all[0]; // the one on screen
    var label = b.getAttribute("data-label") || "Copy";
    var done = b.getAttribute("data-done") || "Copied";
    function mark() {
      b.textContent = done;
      setTimeout(function () { b.textContent = label; }, 1500);
    }
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(pre.innerText).then(mark).catch(function () {});
    }
  });
});

document.querySelectorAll("[data-slides]").forEach(function (box) {
  // Commands to swipe through. Scrolling is native (finger, trackpad, keyboard);
  // this only keeps the name, the counter and the dots in step, and drives the arrows.
  var track = box.querySelector(".track");
  var slides = track.querySelectorAll("pre");
  var dots = box.querySelectorAll(".dots i");
  var pos = box.querySelector("[data-pos]");
  var name = box.querySelector(".bar [data-name]");
  function index() {
    var w = track.clientWidth || 1;
    return Math.max(0, Math.min(slides.length - 1, Math.round(track.scrollLeft / w)));
  }
  function show() {
    var i = index();
    box.setAttribute("data-i", i);
    if (pos) pos.textContent = i + 1;
    if (name) name.textContent = slides[i].getAttribute("data-name") || "";
    dots.forEach(function (d, n) {
      d.className = n === i ? "on" : "";
    });
  }
  function go(step) {
    var i = (index() + step + slides.length) % slides.length;
    var calm = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    track.scrollTo({ left: i * track.clientWidth, behavior: calm ? "auto" : "smooth" });
  }
  track.addEventListener("scroll", show, { passive: true });
  box.querySelector("[data-prev]").addEventListener("click", function () { go(-1); });
  box.querySelector("[data-next]").addEventListener("click", function () { go(1); });
  show();
});

document.querySelectorAll(".aud button").forEach(function (b) {
  b.addEventListener("click", function () {
    b.parentNode.querySelectorAll("button").forEach(function (x) {
      x.setAttribute("aria-pressed", x === b ? "true" : "false");
    });
    document.querySelectorAll("[data-aud]").forEach(function (p) {
      p.hidden = p.dataset.aud !== b.dataset.a;
    });
  });
});
