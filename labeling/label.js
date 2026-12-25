/* The private labeling page (src/tracker/human_check.py serves it on this computer only).
   Post text is only ever set as text, never as HTML. */
(function () {
  "use strict";
  var app = document.getElementById("app"), status = document.getElementById("status");
  var S, at = 0, draft = {}, busy = false;

  function el(tag, attrs, kids) {
    var node = document.createElement(tag);
    Object.keys(attrs || {}).forEach(function (k) {
      if (k === "onclick") node.addEventListener("click", attrs[k]);
      else if (attrs[k] === true) node.setAttribute(k, "");
      else if (attrs[k] !== false && attrs[k] != null) node.setAttribute(k, attrs[k]);
    });
    [].concat(kids == null ? [] : kids).forEach(function (kid) {
      if (kid != null) node.append(kid);
    });
    return node;
  }
  function show(nodes) { app.replaceChildren.apply(app, nodes.filter(Boolean)); }
  function pct(x) { return Math.round(x * 100) + "%"; }
  function done() { return S.answers.filter(function (a) { return a != null; }).length; }
  function questions() { return S.questions[S.posts[at].module]; }
  function nextOpen(from) {
    for (var i = 1; i <= S.posts.length; i++) {
      var n = (from + i) % S.posts.length;
      if (S.answers[n] == null) return n;
    }
    return -1;
  }
  function post(path, body) {
    return fetch(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) })
      .then(function (r) { return r.json().then(function (j) { if (!r.ok) throw new Error(j.error); return j; }); });
  }
  function failed() {
    busy = false;
    status.textContent = "That wasn’t saved. Check that the labeling window is still running, then try again.";
  }

  function open(n) {
    at = n;
    var a = S.answers[n];
    draft = a && typeof a === "object" ? Object.assign({}, a) : {};
    render();
    window.scrollTo(0, 0);
  }
  function current() {   // the question the number keys answer
    var qs = questions();
    for (var i = 0; i < qs.length; i++) if (!draft[qs[i].field]) return i;
    return -1;
  }
  function pick(field, value) {
    if (busy) return;
    draft[field] = value;
    if (current() === -1) save(Object.assign({}, draft)); else render();
  }
  function save(value) {
    if (busy) return;
    busy = true;
    var n = at, first = S.answers[n] == null;
    post("/api/answer", { n: n, value: value }).then(function () {
      busy = false;
      status.textContent = "";
      S.answers[n] = value;
      var next = nextOpen(n);
      if (next === -1) review(); else open(first ? next : Math.min(n + 1, S.posts.length - 1));
    }).catch(function () { failed(); render(); });
  }

  function render() {
    var p = S.posts[at], a = S.answers[at], active = current();
    var fields = questions().map(function (q, i) {
      return el("fieldset", { "class": i === active ? "active" : "" }, [
        el("legend", {}, q.ask),
        el("div", { "class": "options" }, q.options.map(function (o, k) {
          return el("button", { type: "button", "aria-pressed": String(draft[q.field] === o.value),
            onclick: function () { pick(q.field, o.value); } },
            [el("kbd", { "aria-hidden": "true" }, String(k + 1)), el("span", {}, [o.name, o.help ? el("small", {}, o.help) : null])]);
        }))]);
    });
    var mood = p.module === "mood";
    show([
      el("div", { "class": "top" }, [el("span", {}, "Post " + (at + 1) + " of " + S.posts.length), el("span", {}, done() + " labeled")]),
      el("progress", { max: S.posts.length, value: done(), "aria-label": "Posts labeled" }),
      el("article", { "class": "post" }, [
        el("p", { "class": "muted" }, p.source + (mood && p.topics.length ? " · collected for: " + p.topics.join(", ") : "")),
        el("p", {}, p.text)])
    ].concat(fields, [
      el("div", { "class": "row" }, [
        el("button", { type: "button", "aria-pressed": String(a === "off_topic"), onclick: function () { save("off_topic"); } },
          mood ? "Not about AI, or not about that topic (N)" : "Not about AI (N)"),
        el("button", { type: "button", "aria-pressed": String(a === "unsure"), onclick: function () { save("unsure"); } }, "Can’t tell (U)")]),
      el("div", { "class": "row" }, [
        el("button", { type: "button", disabled: at === 0, onclick: back }, "← Previous"),
        a != null ? el("button", { type: "button", onclick: forward }, "Next →") : null]),
      el("p", { "class": "muted" }, "Press a number to answer the highlighted question. It moves on by itself and saves every post, so you can stop and come back.")
    ]));
  }
  function back() { if (at > 0) open(at - 1); }
  function forward() {
    if (S.answers[at] == null) return;
    if (at + 1 < S.posts.length) open(at + 1);
    else if (nextOpen(at) === -1) review();
    else open(nextOpen(at));
  }

  function intro() {
    show([
      el("h1", {}, "Label " + S.posts.length + " posts, without seeing the AI’s answers"),
      el("p", {}, "You’ll read each post exactly as the AI did, including where long ones are cut off, and answer two questions. At the end you’ll see how often you and the AI agreed."),
      el("p", {}, "Go with your first reading. If you can’t decide, choose “Can’t tell”: that’s useful to know too."),
      el("p", { "class": "muted" }, "This page runs only on your computer. Nothing is published unless you decide to."),
      el("button", { type: "button", "class": "primary", onclick: function () { open(nextOpen(-1)); } }, "Start")]);
  }
  function review() {
    at = S.posts.length - 1;
    show([
      el("h1", {}, "All " + S.posts.length + " posts are labeled"),
      el("p", {}, "Finishing locks your labels, then shows them next to the AI’s. If you want to change any, go back first."),
      el("div", { "class": "row" }, [
        el("button", { type: "button", "class": "primary", onclick: function () {
          post("/api/finish", {}).then(function (s) { S = s; results(); window.scrollTo(0, 0); }).catch(failed);
        } }, "Finish and see results"),
        el("button", { type: "button", onclick: function () { open(at); } }, "Go back")])]);
  }

  function name(module, field, value) {
    var q = S.questions[module].filter(function (x) { return x.field === field; })[0];
    return q.options.filter(function (o) { return o.value === value; })[0].name;
  }
  function results() {
    var r = S.results, differ = [];
    S.posts.forEach(function (p, i) {
      var a = S.answers[i];
      if (typeof a !== "object") return;
      Object.keys(a).forEach(function (f) {
        if (a[f] !== p.first[f]) differ.push(el("article", { "class": "post" }, [
          el("p", { "class": "muted" }, "You: " + name(p.module, f, a[f]) + " · AI: " + name(p.module, f, p.first[f])),
          el("p", {}, p.text),
          /^https:\/\//.test(p.url) ? el("a", { href: p.url, target: "_blank", rel: "noopener noreferrer" }, "Open the post") : null]));
      });
    });
    show([
      el("h1", {}, "How often you and the AI agreed"),
      el("table", {}, [
        el("thead", {}, el("tr", {}, ["Question", "Posts", "Same label", "Likely range"].map(function (h) { return el("th", { scope: "col" }, h); }))),
        el("tbody", {}, r.rows.map(function (x) {
          return el("tr", {}, [x.name, x.n, pct(x.agree), pct(x.low) + " to " + pct(x.high)].map(function (c) { return el("td", {}, String(c)); }));
        }))]),
      r.skeptic ? el("p", {}, "Of " + r.skeptic.n + " bubble posts, the AI called " + r.skeptic.first + " skeptical. You called " + r.skeptic.second + " skeptical.") : null,
      el("p", {}, "You marked " + r.off_topic + " off topic and " + r.unsure + " “can’t tell”. Those are left out of the table."),
      el("p", {}, "Nothing is published yet. To put these numbers on the Method page, tell Claude “publish my labels”. Only post ids and labels are published, never the text."),
      el("h2", {}, "Where you disagreed (" + differ.length + ")")
    ].concat(differ));
  }

  document.addEventListener("keydown", function (e) {
    if (!S || S.finished || e.metaKey || e.ctrlKey || e.altKey || e.repeat || !app.querySelector("fieldset")) return;
    var key = e.key.toLowerCase(), i = current();
    if (key === "n") save("off_topic");
    else if (key === "u") save("unsure");
    else if (key === "arrowleft") back();
    else if (key === "arrowright") forward();
    else if (/^[1-9]$/.test(key) && i !== -1) {
      var o = questions()[i].options[+key - 1];
      if (o) pick(questions()[i].field, o.value);
    }
  });

  fetch("/api/state").then(function (r) { return r.json(); }).then(function (s) {
    S = s;
    if (S.finished) results();
    else if (done() === 0) intro();
    else if (nextOpen(-1) === -1) review();
    else open(nextOpen(-1));
  }).catch(function () { show([el("p", {}, "This page can’t reach the labeling window. Start it again and reload.")]); });
})();
