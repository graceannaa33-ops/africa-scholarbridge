// Africa ScholarBridge — app.js
// Small, dependency-free helpers. Every form still works without JavaScript.

document.addEventListener("DOMContentLoaded", function () {
  // Auto-dismiss flash messages (not page content) after a few seconds.
  document.querySelectorAll(".alert-dismissible.alert-success, .alert-dismissible.alert-info").forEach(function (alertEl) {
    setTimeout(function () {
      if (window.bootstrap && window.bootstrap.Alert) {
        window.bootstrap.Alert.getOrCreateInstance(alertEl).close();
      }
    }, 6000);
  });

  // Confirmation dialog for important actions.
  document.querySelectorAll("[data-confirm]").forEach(function (el) {
    el.addEventListener("click", function (e) {
      if (!confirm(el.getAttribute("data-confirm"))) {
        e.preventDefault();
      }
    });
  });

  // Lists that apply as soon as a choice is made, and forms that ask first.
  document.querySelectorAll("[data-auto-submit]").forEach(function (el) { el.addEventListener("change", function () { el.form.submit(); }); });
  document.querySelectorAll("form[data-confirm-submit]").forEach(function (form) {
    form.addEventListener("submit", function (e) { if (!confirm(form.getAttribute("data-confirm-submit"))) { e.preventDefault(); e.stopImmediatePropagation(); } });
  });

  // Prevent accidental double submission of POST forms (the server also refuses duplicate financial records).
  document.querySelectorAll("form").forEach(function (form) {
    if ((form.getAttribute("method") || "get").toLowerCase() !== "post") return;
    form.addEventListener("submit", function (e) {
      if (form.dataset.submitting) { e.preventDefault(); return; }
      form.dataset.submitting = "1";
      form.classList.add("asb-submitting");
      setTimeout(function () { delete form.dataset.submitting; form.classList.remove("asb-submitting"); }, 8000);
    });
  });

  // Zoom buttons for document previews (review queue).
  var zoomImg = document.getElementById("docImage"), zoomScale = 1;
  document.querySelectorAll("[data-zoom]").forEach(function (b) {
    b.addEventListener("click", function () {
      if (!zoomImg) return;
      var d = parseInt(b.getAttribute("data-zoom"), 10);
      zoomScale = d === 0 ? 1 : Math.min(4, Math.max(0.5, zoomScale + d * 0.5));
      zoomImg.style.transform = "scale(" + zoomScale + ")";
      zoomImg.parentElement.style.overflow = zoomScale > 1 ? "auto" : "";
      zoomImg.parentElement.style.maxHeight = zoomScale > 1 ? "75vh" : "";
    });
  });

  // Searchable dropdowns: a filter box above long <select> lists.
  document.querySelectorAll("select[data-searchable]").forEach(function (select) {
    var input = document.createElement("input");
    input.type = "search";
    input.className = "form-control form-control-sm mb-1 asb-select-filter";
    input.placeholder = "Type to search…";
    input.setAttribute("aria-label", "Filter options for " + (select.labels && select.labels[0] ? select.labels[0].textContent.trim() : "this list"));
    select.parentNode.insertBefore(input, select);
    function filter() {
      var term = input.value.trim().toLowerCase();
      var firstMatch = null;
      Array.prototype.forEach.call(select.options, function (opt) {
        var keep = !opt.value || opt.value === "manual" || !term || opt.text.toLowerCase().indexOf(term) !== -1;
        opt.hidden = !keep;
        if (keep && opt.value && !firstMatch) firstMatch = opt;
      });
      return firstMatch;
    }
    input.addEventListener("input", filter);
    input.addEventListener("keydown", function (e) {
      if (e.key === "Enter") {
        e.preventDefault();
        var match = filter();
        if (match) { select.value = match.value; select.dispatchEvent(new Event("change", {bubbles: true})); }
      }
    });
    select.addEventListener("asb:options-changed", function () { input.value = ""; filter(); });
  });
});

// University directory: show only the countries of the chosen continent, and find a programme in a long list.
document.addEventListener("DOMContentLoaded", function () {
  var continent = document.querySelector("[data-continent]");
  var country = document.querySelector("[data-country]");
  if (continent && country) {
    var options = Array.prototype.slice.call(country.options);
    var refresh = function () {
      var chosen = country.value;
      country.innerHTML = "";
      options.forEach(function (o) {
        if (!o.value || !continent.value || o.getAttribute("data-in") === continent.value) country.appendChild(o);
      });
      country.value = chosen;
      if (country.selectedIndex < 0) country.value = "";
    };
    continent.addEventListener("change", refresh);
    refresh();
  }
  var find = document.querySelector("[data-programme-find]");
  if (find) {
    var items = document.querySelectorAll("[data-programme-list] li");
    find.addEventListener("input", function () {
      var words = find.value.toLowerCase().split(/\s+/).filter(Boolean);
      items.forEach(function (li) {
        var text = li.textContent.toLowerCase();
        li.hidden = !words.every(function (w) { return text.indexOf(w) !== -1; });
      });
    });
  }
});

// Passport and visa question: show only the upload fields and the help that fit the answer.
document.addEventListener("DOMContentLoaded", function () {
  var question = document.querySelector("form[data-travel-question]");
  if (question) question.addEventListener("change", function () {
    var r = question.querySelector('input[type="radio"]:checked'), answer = r ? r.value : "";
    var all = answer === "both" || answer === "later";
    var show = {passport: all || answer === "passport_only", visa: all || answer === "visa_only"};
    document.querySelectorAll("[data-travel-upload]").forEach(function (el) {
      if (!el.hasAttribute("data-keep")) el.hidden = !show[el.getAttribute("data-travel-upload")];
    });
    document.querySelectorAll("[data-travel-help]").forEach(function (el) { el.hidden = !answer || answer === "both"; });
    var missing = {passport_only: "student visa", visa_only: "passport", need_both: "passport and student visa"}[answer];
    if (missing) document.querySelectorAll("[data-travel-missing]").forEach(function (el) { el.textContent = missing; });
  });
  document.querySelectorAll("form[data-travel-form]").forEach(function (form) {
    form.addEventListener("change", function () {
      ["passport", "visa"].forEach(function (part) {
        var r = form.querySelector('input[name="' + part + '_status"]:checked'), d = form.querySelector('[data-travel-details="' + part + '"]');
        if (d) d.hidden = !r || r.value !== (part === "passport" ? form.dataset.passportValid : form.dataset.visaIssued);
      });
    });
  });
  document.querySelectorAll("[data-reveals]").forEach(function (box) {
    box.addEventListener("change", function () { document.getElementById(box.getAttribute("data-reveals")).hidden = !box.checked; });
  });
});

// Show or hide a password. Each field has its own button, and the typed value never changes.
document.addEventListener("DOMContentLoaded", function () {
  document.querySelectorAll("[data-toggle-password]").forEach(function (button) {
    var input = document.getElementById(button.getAttribute("data-toggle-password"));
    var label = button.getAttribute("aria-label").replace(/^Show /, "");
    function set(visible) {
      input.type = visible ? "text" : "password";
      button.setAttribute("aria-pressed", visible ? "true" : "false");
      button.setAttribute("aria-label", (visible ? "Hide " : "Show ") + label);
      button.querySelector("[data-eye-text]").textContent = visible ? "Hide" : "Show";
      button.querySelector("i").className = visible ? "bi bi-eye-slash" : "bi bi-eye";
    }
    button.addEventListener("click", function () { set(input.type === "password"); });
    if (input.form) input.form.addEventListener("submit", function () { set(false); });
  });

  var form = document.querySelector("form[data-register]");
  if (!form) return;
  var password = form.querySelector("#password"), confirmField = form.querySelector("#confirm_password");
  var strength = form.querySelector("[data-strength]"), match = form.querySelector("[data-match]");
  function tell(el, text, tone) { el.textContent = text; el.className = "small mt-1 " + (tone || "text-muted"); }
  function check() {
    var p = password.value;
    if (!p) tell(strength, "");
    else if (p.length < 8) tell(strength, "Add " + (8 - p.length) + " more character" + (p.length === 7 ? "" : "s") + ".", "text-danger");
    else if (!/[A-Za-z\u00C0-\u024F]/.test(p) || !/\d/.test(p)) tell(strength, "Add at least one letter and one number.", "text-danger");
    else if (p.length >= 12) tell(strength, "Strong password.", "text-success");
    else tell(strength, "Good password. A longer one is even safer.", "text-success");
    if (!confirmField.value) tell(match, "");
    else if (confirmField.value === p) tell(match, "The passwords match.", "text-success");
    else tell(match, "The passwords do not match yet.", "text-danger");
  }
  password.addEventListener("input", check);
  confirmField.addEventListener("input", check);
});

// Country picker for registration: search by name or code, with flags; fills in the calling code.
// Without JavaScript the ordinary list is used.
document.addEventListener("DOMContentLoaded", function () {
  var select = document.querySelector("select[data-country-picker]");
  if (!select) return;
  var flags = select.getAttribute("data-flags"), dialFlag = document.querySelector("[data-dial-flag]"), dialCode = document.querySelector("[data-dial-code]");
  var options = Array.prototype.filter.call(select.options, function (o) { return o.value; });
  var plain = function (t) { return t.normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase(); };
  var wrap = document.createElement("div"), input = document.createElement("input"), flag = document.createElement("img"), list = document.createElement("ul");
  wrap.className = "asb-country";
  input.type = "text"; input.className = select.className.replace("form-select", "form-control"); input.placeholder = "Type to search, or choose from the list";
  input.id = "country-search"; input.autocomplete = "off";
  [["role", "combobox"], ["aria-expanded", "false"], ["aria-controls", "country-list"], ["aria-autocomplete", "list"]].forEach(function (a) { input.setAttribute(a[0], a[1]); });
  flag.className = "asb-country-flag"; flag.alt = ""; flag.hidden = true;
  list.id = "country-list"; list.className = "asb-country-list"; list.setAttribute("role", "listbox"); list.setAttribute("aria-label", "African countries"); list.hidden = true;
  wrap.appendChild(flag); wrap.appendChild(input); wrap.appendChild(list);
  select.parentNode.insertBefore(wrap, select); select.hidden = true;
  document.querySelector('label[for="country"]').setAttribute("for", "country-search");
  var shown = [], active = -1;

  function current() { return select.selectedIndex > 0 ? select.options[select.selectedIndex] : null; }
  function sync() {
    var o = current();
    input.value = o ? o.value : "";
    [flag, dialFlag].forEach(function (img) { img.hidden = !o; if (o) img.src = flags + o.getAttribute("data-iso") + ".svg"; });
    wrap.classList.toggle("has-flag", !!o);
    dialCode.textContent = o ? o.getAttribute("data-code") : "Code";
  }
  function close() { list.hidden = true; input.setAttribute("aria-expanded", "false"); input.removeAttribute("aria-activedescendant"); active = -1; }
  function mark(i) {
    active = i;
    Array.prototype.forEach.call(list.children, function (li, n) { li.setAttribute("aria-selected", n === i ? "true" : "false"); });
    if (list.children[i]) { input.setAttribute("aria-activedescendant", list.children[i].id); list.children[i].scrollIntoView({block: "nearest"}); }
  }
  function choose(o) { select.value = o.value; sync(); close(); }
  function open(term) {
    var t = plain(term || "").trim();
    shown = options.filter(function (o) { return !t || plain(o.value).indexOf(t) !== -1 || o.getAttribute("data-code").indexOf(t) === (t[0] === "+" ? 0 : 1); });
    list.innerHTML = "";
    shown.forEach(function (o, n) {
      var li = document.createElement("li"), img = document.createElement("img"), name = document.createElement("span"), code = document.createElement("span");
      li.id = "country-" + o.getAttribute("data-iso"); li.setAttribute("role", "option"); li.setAttribute("aria-selected", "false");
      img.src = flags + o.getAttribute("data-iso") + ".svg"; img.alt = ""; img.width = 24; img.height = 18;
      name.textContent = o.value; code.textContent = o.getAttribute("data-code"); code.className = "asb-code";
      li.appendChild(img); li.appendChild(name); li.appendChild(code);
      li.addEventListener("mousedown", function (e) { e.preventDefault(); choose(o); });
      list.appendChild(li);
    });
    if (!shown.length) { var none = document.createElement("li"); none.textContent = "No African country matches."; none.setAttribute("role", "presentation"); list.appendChild(none); }
    list.hidden = false; input.setAttribute("aria-expanded", "true");
    if (shown.length && t) mark(0);
  }
  input.addEventListener("focus", function () { input.select(); open(""); });
  input.addEventListener("click", function () { if (list.hidden) open(""); });
  input.addEventListener("input", function () { open(input.value); });
  input.addEventListener("blur", function () {
    var typed = plain(input.value).trim(), exact = options.filter(function (o) { return plain(o.value) === typed; })[0];
    if (exact) select.value = exact.value; else if (!typed) select.value = "";
    sync(); close();
  });
  input.addEventListener("keydown", function (e) {
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      if (list.hidden) open("");
      if (shown.length) mark((active + (e.key === "ArrowDown" ? 1 : -1) + shown.length) % shown.length);
    } else if (e.key === "Enter" && !list.hidden) { e.preventDefault(); if (shown[active]) choose(shown[active]); }
    else if (e.key === "Escape") { sync(); close(); }
  });
  sync();
});

// Automatic saving of the application form. The buttons still work without it.
document.addEventListener("DOMContentLoaded", function () {
  var form = document.querySelector("form[data-autosave]");
  if (!form || !window.fetch) return;
  var status = form.querySelector("[data-autosave-status]"), timer = null, leaving = false, running = null;
  function say(text) { if (status) status.textContent = text; }
  function save() {
    if (leaving) return;
    if (running) running.abort();
    running = new AbortController();
    say("Saving…");
    fetch(form.getAttribute("data-autosave"), {method: "POST", body: new FormData(form), credentials: "same-origin", signal: running.signal})
      .then(function (r) {
        if ((r.headers.get("content-type") || "").indexOf("json") === -1) throw new Error("not saved");
        return r.json();
      })
      .then(function (d) {
        if (d.saved) say(d.message ? "Saved. " + d.message : "Saved " + new Date().toLocaleTimeString([], {hour: "2-digit", minute: "2-digit"}));
        else say(d.message || "Not saved yet. Press Save and Continue.");
      })
      .catch(function (e) { if (e.name !== "AbortError") say("Not saved yet. Press Save and Continue."); });
  }
  form.addEventListener("input", function () { clearTimeout(timer); timer = setTimeout(save, 1500); });
  form.addEventListener("submit", function () { leaving = true; clearTimeout(timer); if (running) running.abort(); });
});

// Requested amount: never worth more than the limit in Kenya shillings, whichever currency is chosen.
document.addEventListener("DOMContentLoaded", function () {
  var amount = document.querySelector("[data-amount-limits]"), currency = document.querySelector("[data-amount-currency]");
  if (!amount || !currency) return;
  var limits = JSON.parse(amount.getAttribute("data-amount-limits")), note = document.querySelector("[data-amount-limit]");
  function check() {
    var clean = amount.value.replace(/[^\d.]/g, ""), max = limits[currency.value];
    if (clean !== amount.value) amount.value = clean;
    if (max !== undefined && parseFloat(clean) > max) amount.value = String(max);
  }
  amount.addEventListener("input", check);
  currency.addEventListener("change", function () {
    var max = limits[currency.value];
    note.textContent = max === undefined || currency.value === "KES" ? "" : ", which is " + currency.value + " " + max.toLocaleString("en-US");
    check();
  });
});

// Long admin menu: keep the current entry in view.
document.addEventListener("DOMContentLoaded", function () {
  var box = document.getElementById("adminSidebar"), here = box && box.querySelector(".nav-link.active");
  if (here && box.scrollHeight > box.clientHeight) box.scrollTop = Math.max(0, here.offsetTop - box.clientHeight / 2);
});

// Document upload: checks the file first, then shows how much has been sent. Without JavaScript the form works as usual.
document.addEventListener("DOMContentLoaded", function () {
  var MAX = 8 * 1024 * 1024;
  document.querySelectorAll("form[data-upload]").forEach(function (form) {
    var input = form.querySelector('input[type="file"]'), state = document.createElement("div"), text = document.createElement("span");
    state.className = "asb-upload-state"; state.setAttribute("role", "status"); state.setAttribute("aria-live", "polite"); state.hidden = true;
    state.appendChild(text); form.appendChild(state);
    function say(message, bad) { state.hidden = !message; text.textContent = message; text.className = bad ? "text-danger" : ""; }
    function problem() {
      var f = input.files[0];
      if (!f) return "";
      if (!/\.(pdf|jpe?g|png)$/i.test(f.name)) return "Choose a PDF, JPG or PNG file.";
      if (f.size > MAX) return "This file is " + (f.size / 1048576).toFixed(1) + " MB. The largest size is 8 MB.";
      return "";
    }
    input.addEventListener("change", function () { say(problem(), true); });
    form.addEventListener("submit", function (e) {
      if (e.defaultPrevented || !window.FormData) return;
      var wrong = problem();
      if (wrong) { e.preventDefault(); delete form.dataset.submitting; form.classList.remove("asb-submitting"); say(wrong, true); return; }
      e.preventDefault();
      var bar = document.createElement("progress"), xhr = new XMLHttpRequest(), button = form.querySelector("button");
      bar.max = 100; bar.value = 0; say("Uploading… 0%"); state.appendChild(bar); button.disabled = true;
      function failed(message) { bar.remove(); button.disabled = false; delete form.dataset.submitting; form.classList.remove("asb-submitting"); say(message, true); }
      xhr.upload.onprogress = function (p) {
        if (!p.lengthComputable) return;
        var done = Math.round(100 * p.loaded / p.total);
        bar.value = done; text.textContent = done < 100 ? "Uploading… " + done + "%" : "Checking your document. This can take up to a minute…";
        if (done >= 100) bar.removeAttribute("value");
      };
      xhr.onload = function () {
        var next = "";
        try { next = JSON.parse(xhr.responseText).next; } catch (_e) { next = ""; }
        if (xhr.status === 200 && next) {
          var target = new URL(next, location.href);
          if (target.pathname === location.pathname) { location.hash = target.hash || "#doc-" + form.querySelector('[name="document_key"]').value; location.reload(); } else location.assign(target);
        } else failed(xhr.status === 413 ? "The file is too large. The largest size is 8 MB." : "The file was not uploaded. Reload the page and try again.");
      };
      xhr.onerror = function () { failed("The connection was lost. Your file was not uploaded. Try again."); };
      xhr.open("POST", form.action); xhr.setRequestHeader("X-Upload", "1"); xhr.send(new FormData(form));
    });
  });
  // v27: a table that is wider than the screen can be scrolled with the arrow keys too.
  function reachTables() {
    document.querySelectorAll(".table-responsive").forEach(function (box) {
      if (box.scrollWidth <= box.clientWidth || box.hasAttribute("tabindex")) return;
      box.tabIndex = 0; box.setAttribute("role", "group");
      if (!box.hasAttribute("aria-label")) box.setAttribute("aria-label", "Table, scroll sideways for more");
    });
  }
  // v27.2: the staff dashboard brings itself up to date every minute while it is being looked at.
  var live = document.querySelector("[data-live]");
  if (live && window.fetch) {
    var said = document.querySelector("[data-live-status]"), last = null, stopped = false, busy = false;
    var tell = function (text) { if (said) said.textContent = text; };
    var clock = function () { return new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }); };
    var key = function (el) { return el && (el.getAttribute("href") || "") + "|" + el.textContent.replace(/[\d,\s]+/g, " ").trim(); };
    var update = function () {
      if (stopped || busy || document.hidden || live.querySelector(".asb-submitting")) return;
      busy = true;
      fetch(live.getAttribute("data-live"), { credentials: "same-origin", cache: "no-store" }).then(function (r) {
        if (!r.headers.get("X-Dashboard")) {
          if (r.ok) { stopped = true; tell("You are logged out. Reload this page to log in again."); } else { tell("The figures could not be updated. Trying again soon."); }
          return null;
        }
        return r.text();
      }).then(function (html) {
        busy = false;
        if (html === null) return;
        if (html !== last) {
          var open = {}, focused = live.contains(document.activeElement) ? key(document.activeElement) : null;
          live.querySelectorAll("details[data-keep]").forEach(function (d) { open[d.getAttribute("data-keep")] = d.open; });
          live.innerHTML = html;  // our own page, made by the same template
          live.querySelectorAll("details[data-keep]").forEach(function (d) { d.open = !!open[d.getAttribute("data-keep")]; });
          if (focused) Array.prototype.some.call(live.querySelectorAll("a, button, summary"), function (el) { if (key(el) === focused) { el.focus({ preventScroll: true }); return true; } return false; });
          last = html;
        }
        tell("Updated automatically at " + clock() + ".");
      }).catch(function () { busy = false; tell("No connection. The figures may be old."); });
    };
    tell("This page updates itself every minute.");
    setInterval(update, 60000);
    document.addEventListener("visibilitychange", function () { if (!document.hidden) update(); });
  }
  reachTables(); window.addEventListener("resize", reachTables);
});
