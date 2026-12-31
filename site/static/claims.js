// Test a claim. Runs in the visitor's browser on /data/claims.json (daily counts, no post text).
// Nothing typed here is sent anywhere. The math is a port of src/tracker/stats.py and claims.py;
// tests/test_claims.py checks that both give the same answers.
(function (root) {
  "use strict";
  var MIN_DAYS = 4;

  // ---------------------------------------------------------------- statistics
  function lgamma(x) {
    var g = [676.5203681218851, -1259.1392167224028, 771.32342877765313, -176.61502916214059,
      12.507343278686905, -0.13857109526572012, 9.9843695780195716e-6, 1.5056327351493116e-7];
    if (x < 0.5) return Math.log(Math.PI / Math.sin(Math.PI * x)) - lgamma(1 - x);
    x -= 1;
    var a = 0.99999999999980993, t = x + 7.5;
    for (var i = 0; i < 8; i++) a += g[i] / (x + i + 1);
    return 0.5 * Math.log(2 * Math.PI) + (x + 0.5) * Math.log(t) - t + Math.log(a);
  }
  function betacf(a, b, x) {
    var tiny = 1e-300, c = 1, d = 1 - (a + b) * x / (a + 1), h;
    d = 1 / (Math.abs(d) > tiny ? d : tiny); h = d;
    for (var m = 1; m < 300; m++) {
      var steps = [m * (b - m) * x / ((a + 2 * m - 1) * (a + 2 * m)),
        -(a + m) * (a + b + m) * x / ((a + 2 * m) * (a + 2 * m + 1))];
      for (var k = 0; k < 2; k++) {
        d = 1 + steps[k] * d; d = 1 / (Math.abs(d) > tiny ? d : tiny);
        c = 1 + steps[k] / c; c = Math.abs(c) > tiny ? c : tiny;
        h *= d * c;
      }
      if (Math.abs(d * c - 1) < 1e-12) break;
    }
    return h;
  }
  function betainc(a, b, x) {
    if (x <= 0) return 0;
    if (x >= 1) return 1;
    var front = Math.exp(lgamma(a + b) - lgamma(a) - lgamma(b) + a * Math.log(x) + b * Math.log(1 - x));
    return x < (a + 1) / (a + b + 2) ? front * betacf(a, b, x) / a : 1 - front * betacf(b, a, 1 - x) / b;
  }
  function tCrit(df) {
    var lo = 0, hi = 1000;
    for (var i = 0; i < 80; i++) {
      var mid = (lo + hi) / 2;
      if (betainc(df / 2, 0.5, df / (df + mid * mid)) > 0.05) lo = mid; else hi = mid;
    }
    return (lo + hi) / 2;
  }
  function est(value, se, df, n, days) {
    return { value: value, se: se, df: df, n: n, days: days, margin: se ? tCrit(df) * se : 0 };
  }
  function sum(rows, i) { return rows.reduce(function (t, r) { return t + r[i]; }, 0); }
  function share(rows, accounts) {
    rows = rows.filter(function (r) { return r[1]; });
    var k = rows.length, total = sum(rows, 1);
    if (k < MIN_DAYS) return null;
    var hits = sum(rows, 0), p = hits / total;
    var cluster = k / (k - 1) * rows.reduce(function (t, r) { return t + Math.pow(r[0] - p * r[1], 2); }, 0) / (total * total);
    var q = (hits + 2) / (total + 4);
    return est(p, Math.sqrt(Math.max(cluster, q * (1 - q) / total) + accounts * accounts), k - 1, total, k);
  }
  function difference(a, b) {
    if (!a || !b) return null;
    var va = a.se * a.se, vb = b.se * b.se;
    return est(a.value - b.value, Math.sqrt(va + vb), Math.pow(va + vb, 2) / (va * va / a.df + vb * vb / b.df),
      a.n + b.n, Math.min(a.days, b.days));
  }
  function paired(rows, accounts) {
    rows = rows.filter(function (r) { return r[2]; });
    var k = rows.length, total = sum(rows, 2);
    if (k < MIN_DAYS) return null;
    var x = sum(rows, 0), y = sum(rows, 1), d = (x - y) / total;
    var cluster = k / (k - 1) * rows.reduce(function (t, r) { return t + Math.pow(r[0] - r[1] - d * r[2], 2); }, 0) / (total * total);
    var px = (x + 1) / (total + 2), py = (y + 1) / (total + 2);
    return est(d, Math.sqrt(Math.max(cluster, (px + py - Math.pow(px - py, 2)) / total) + accounts * accounts), k - 1, total, k);
  }

  // ---------------------------------------------------------------- the test
  function addDays(iso, n) {
    var d = new Date(iso + "T00:00:00Z");
    d.setUTCDate(d.getUTCDate() + n);
    return d.toISOString().slice(0, 10);
  }
  function span(tab, days, back) {
    var last = tab.days[tab.days.length - 1];
    if (!days) return [tab.days[0], last];
    var end = addDays(last, -days * (back || 0));
    return [addDays(end, 1 - days), end];
  }
  // What accounts that post on many days add to the error (claims.accounts_se). The file holds it per
  // period and slice; a slice without one day uses the whole period's value.
  var CUTS = ["any", "any-once", "bluesky", "bluesky-once"];
  function accountsSe(tab, subject, measures, days, back, cut) {
    if (cut.sources && (cut.sources.length !== 1 || cut.sources[0] !== "bluesky")) return 0;
    var s = tab.subjects[subject], at = function (m) { return s.measures.indexOf(m); };
    var k = CUTS.indexOf((cut.sources ? "bluesky" : "any") + (cut.once ? "-once" : "")), key = days + (back ? "-before" : "");
    if (measures.length === 1) return s.accounts.share[key][k][at(measures[0])];
    var i = Math.min(at(measures[0]), at(measures[1])), j = Math.max(at(measures[0]), at(measures[1])), n = 0;
    for (var a = 0; a < s.measures.length; a++)
      for (var b = a + 1; b < s.measures.length; b++) {
        if (tab.measures[s.measures[a]].field !== tab.measures[s.measures[b]].field) continue;
        if (a === i && b === j) return s.accounts.gap[key][k][n];
        n += 1;
      }
    return 0;
  }
  function rows(tab, subject, measures, win, cut) {
    var s = tab.subjects[subject], grid = cut.once ? s.once : s.counts, out = [];
    var cols = measures.map(function (m) { return s.measures.indexOf(m) + 1; }).concat([0]);
    tab.days.forEach(function (d, k) {
      if (d < win[0] || d > win[1] || d === cut.skip) return;
      var bare = (cut.sources || tab.sources).some(function (src) {   // labeled before this label existed
        return cols.some(function (i) { return grid[src][k][i] === null; });
      });
      if (bare) return;
      out.push(cols.map(function (i) {
        return (cut.sources || tab.sources).reduce(function (t, src) { return t + grid[src][k][i]; }, 0);
      }));
    });
    return out;
  }
  function compare(tab, c, cut) {
    cut = Object.assign({}, cut);
    if (!cut.sources && c.source && c.source !== "any") cut.sources = [c.source];
    var parts = c.against.split(":"), kind = parts[0], arg = parts[1], b, d;
    function side(subject, measure, back) {
      return share(rows(tab, subject, [measure], span(tab, c.days, back), cut), accountsSe(tab, subject, [measure], c.days, back, cut));
    }
    var a = side(c.subject, c.measure);
    if (kind === "topic") {
      b = side(arg, c.measure); d = difference(a, b);
    } else if (kind === "before") {
      b = c.days ? side(c.subject, c.measure, 1) : null; d = difference(a, b);
    } else if (kind === "measure") {
      var both = [c.measure, arg];
      b = side(c.subject, arg);
      d = paired(rows(tab, c.subject, both, span(tab, c.days), cut), accountsSe(tab, c.subject, both, c.days, 0, cut));
    } else {
      b = { value: arg / 100, se: 0, margin: 0, df: 1, n: tab.min_posts };
      d = a && est(a.value - b.value, a.se, a.df, a.n, a.days);
    }
    if (!a || !b || !d || Math.min(a.n, b.n) < tab.min_posts) return null;
    return { a: a, b: b, d: d };
  }
  function verdict(d, more) {
    if (Math.abs(d.value) <= d.margin) return "unclear";
    return (d.value > 0) === more ? "yes" : "no";
  }
  // The second reader (agreement.reread and claims.reread): what a gap would be by its labels. Each of our
  // labels counts for the share of such posts it would call the same, plus what is left over on the topic itself.
  function mean(cells) {
    var n = 0, total = 0, square = 1;
    cells.forEach(function (c) { n += c[1]; total += c[0] * c[1]; square += c[0] * c[0] * c[1]; });
    return [total / n, Math.max(square / n - Math.pow(total / n, 2), 0) / n];
  }
  function moduleOf(subject) { return subject === "bubble" || subject === "slop" ? subject : "mood"; }
  function audited(tab, subject, measure) { return (tab.audit.modules[moduleOf(subject)] || {})[tab.measures[measure].field]; }
  function mix(tab, c, subject, field) {
    var names = tab.subjects[subject].measures.filter(function (m) { return tab.measures[m].field === field; });
    var got = rows(tab, subject, names, span(tab, c.days), c.source && c.source !== "any" ? { sources: [c.source] } : {});
    var total = sum(got, names.length), rest = total, out = {};
    names.forEach(function (m, i) { var n = sum(got, i); rest -= n; if (n) out[tab.measures[m].label] = n / total; });
    if (rest) out.other = rest / total;
    return out;
  }
  function reread(tab, c, d) {
    var g = c.against.split(":"), field = tab.measures[c.measure].field, label = tab.measures[c.measure].label;
    var minus = g[0] === "measure" ? tab.measures[g[1]].label : null, parts = {}, value = 0, square = d.se * d.se, own = false;
    var subjects = g[0] === "topic" ? [c.subject, g[1]] : g[0] === "before" ? [] : [c.subject];
    if (!subjects.length || subjects.some(function (s) { return !audited(tab, s, c.measure); })) return null;
    function w(x) { return (x === label ? 1 : 0) - (x === minus ? 1 : 0); }
    function cells(row, less) { return Object.keys(row).map(function (b) { return [w(b) - less, row[b]]; }); }
    subjects.forEach(function (s, i) {
      var sign = i ? -1 : 1, id = moduleOf(s), table = audited(tab, s, c.measure).table, part = parts[id];
      if (!part) {
        part = parts[id] = { rates: {}, weights: {} };
        Object.keys(table).forEach(function (a) { part.rates[a] = mean(cells(table[a], 0)); });
      }
      var ours = mix(tab, c, s, field), topic = ((tab.audit.topics || {})[s] || {})[field];      // a cached counts file may lack topics
      Object.keys(ours).forEach(function (a) { part.weights[a] = (part.weights[a] || 0) + sign * ours[a]; });
      if (!topic) return;
      own = true;
      var left = mean([].concat.apply([], Object.keys(topic).map(function (a) { return cells(topic[a], part.rates[a][0]); })));
      value += sign * left[0]; square += left[1];
    });
    if (subjects.length === 2 && Object.keys(parts).length === 1 && !own) return null;
    Object.keys(parts).forEach(function (id) {
      Object.keys(parts[id].weights).forEach(function (a) {
        var weight = parts[id].weights[a], rate = parts[id].rates[a] || [w(a), 1];
        value += weight * rate[0]; square += weight * weight * rate[1];
      });
    });
    return est(value - (g[0] === "share" ? g[1] / 100 : 0), Math.sqrt(square), d.df, d.n, d.days);
  }
  function test(tab, c) {
    var main = compare(tab, c);
    if (!main) return { verdict: "none", checks: [], flips: [], labels_matter: false, reread: null };
    var out = { verdict: verdict(main.d, c.more), a: main.a, b: main.b, d: main.d, checks: [] };
    var cuts = c.source && c.source !== "any" ? [] : [["Bluesky only", { sources: ["bluesky"] }], ["Hacker News only", { sources: ["hn"] }]];
    cuts.concat([["One post per account per day", { once: true }]]).forEach(function (k) {
      var r = compare(tab, c, k[1]);
      out.checks.push({ name: k[0], d: r && r.d, verdict: r ? verdict(r.d, c.more) : "none" });
    });
    var win = span(tab, c.days), sign = main.d.value > 0 ? 1 : -1, worst = null;
    tab.days.forEach(function (day) {
      if (day < win[0] || day > win[1]) return;
      var r = compare(tab, c, { skip: day });
      if (r && (!worst || sign * r.d.value < sign * worst.value)) worst = r.d;
    });
    if (worst) out.checks.push({ name: "Without its most influential day", d: worst, verdict: verdict(worst, c.more) });
    var opposite = { yes: "no", no: "yes" }[out.verdict];
    out.flips = out.checks.filter(function (k) { return opposite && k.verdict === opposite; }).map(function (k) { return k.name; });
    out.reread = reread(tab, c, main.d);
    if (out.reread) out.checks.push({ name: "As a second reader would label it", d: out.reread, verdict: verdict(out.reread, c.more) });
    out.labels_matter = !!(out.reread && opposite && verdict(out.reread, c.more) !== out.verdict);
    return out;
  }

  // ---------------------------------------------------------------- reading a typed claim
  var SUBJECT_WORDS = [
    ["ai_general", /\bai in general\b|\bgeneral ai\b/], ["openai", /\bopen ?ai\b|\bchat ?gpt\b|\bgpt\b|\baltman\b/],
    ["anthropic", /\banthropic\b|\bclaude\b|\bamodei\b/], ["google_gemini", /\bgoogle\b|\bgemini\b|\bdeepmind\b/],
    ["meta_ai", /\bmeta\b|\bllama\b|\bzuckerberg\b/], ["xai_grok", /\bx\.?ai\b|\bgrok\b|\bmusk\b|\belon\b/],
    ["data_centers", /\bdata ?-?cent(er|re)s?\b/], ["ai_jobs", /\bjobs?\b|\blayoffs?\b|\bemployment\b|\bunemployment\b|\bworkers?\b|\bcareers?\b/],
    ["agi", /\bagi\b|\bsuper ?-?intelligence\b|\basi\b/], ["ai_startups", /\bstart-?ups?\b|\bfounders?\b/],
    ["bubble", /\bbubble\b|\bhype\b|\bovervalued\b|\bvaluations?\b/], ["slop", /\bslop\b|\bai[- ]generated\b/]];
  // "fear" is not a label: it means doom for AI and AGI, and a bad mood for jobs or data centers.
  var MEASURE_WORDS = [
    ["doom", /\bdoom\w*|\bapocaly\w+|\bextinct\w+|\bexistential\b|\bkills? us\b/],
    ["fear", /\bscar(ed|y)\b|\bafraid\b|\bfear\w*|\bterrif\w+|\bfrighten\w+|\bpanic\w*|\bdanger\w*|\bthreat\w*/],
    ["utopia", /\butopia\w*|\babundance\b|\bcures?\b|\bbreakthroughs?\b|\bsave the world\b/],
    ["skeptic", /\bs[kc]eptic\w*|\boverhyped\b|\bovervalued\b|\bdoubt\w*|\b(is|isn't|not|in|there's|it's) (a |an |the )?(ai )?bubble\b|\bbubble\b.*\b(pop|burst|crash|collaps|deflat)\w*|\b(all|just|only) hype\b|\btoo (high|expensive)\b/],
    ["booster", /\bboosters?\b|\bbull(s|ish)?\b|\bbelievers?\b/], ["joke", /\bjok\w+|\bmemes?\b/],
    ["negative", /\bnegativ\w*|\bhat(e|es|ed|ing)\b|\bdislik\w+|\bangr\w+|\bagainst\b|\bbad\b|\bwors\w+|\bcritic\w*|\bdown on\b|\bsour\w*|\bgloom\w*|\bpessimis\w+|\bbacklash\b|\bunpopular\b|\bdistrust\w*|\bworr\w+|\banxi\w+|\bnervous\b|\bconcern\w*|\bannoy\w*|\b(tired|sick) of\b|\bfed up\b|\bfrustrat\w+|\boutrag\w+|\bresent\w*|\bruin\w*|\bdark\w*|\bhostil\w+|\bcomplain\w*|\bcooling\b/],
    ["positive", /\bpositiv\w*|\blov(e|es|ed|ing)\b|\blikes?\b|\bliked\b|\bexcit\w+|\bbetter\b|\bgood\b|\bfavou?r\w*|\bpopular(ity)?\b|\boptimis\w+|\btrust\w*|\benthusias\w+|\bhope\w*|\bhappy\b|\bwarm\w*|\bembrac\w+|\bimpress\w+|\bimprov\w+|\bsupport\w*/],
    ["regulation", /\bregulat\w+|\bethic\w*|\bcopyright\b|\blaws?\b|\bsafety\b|\brules\b|\blawsuits?\b/],
    ["economic", /\bmoney\b|\beconom\w+|\bcosts?\b|\bprofits?\b/], ["everyday", /\beveryday\b|\bpractical\b|\btools?\b|\busing\b|\buseful\b/]];
  var MILD = ["regulation", "economic", "everyday"];      // "AI tools are loved" is about love, not tools
  var FIELD = { negative: "mood", positive: "mood", doom: "frame", utopia: "frame", regulation: "frame", economic: "frame", everyday: "frame",
    skeptic: "stance", booster: "stance", joke: "stance" };
  var PLACES = {
    slop: [["art", /\barts?\b|\bbooks?\b|\bmusic\b|\bimages?\b/], ["feeds", /\bfeeds?\b|\bsocial\b/], ["marketing", /\bmarketing\b|\bads?\b|\badvert\w+/],
      ["code", /\bcode\b|\bcoding\b/], ["search", /\bsearch\b/], ["support", /\bsupport\b|\bchatbots?\b/]],
    bubble: [["valuations", /\bvaluations?\b|\bstocks?\b/], ["capex", /\bspending\b|\bcapex\b|\bdata ?-?cent(er|re)s?\b/], ["jobs", /\bjobs?\b|\blayoffs?\b/],
      ["capabilities", /\bwhat (ai|it) can do\b|\bcapabilit\w+|\babilit\w+/]] };
  var UNTRACKED = /\b(nvidia|microsoft|copilot|apple|siri|amazon|alexa|perplexity|mistral|deepseek|qwen|cursor|midjourney|hugging ?face|tesla|crypto|robots?|self[- ]driving|agents?|art|artists?|music|images?|videos?|books?|writers?|coding|code|search|schools?|teachers?|students?|education|healthcare|doctors?|china|europe|republicans?|democrats?|gen ?z|boomers?|women|men|teens?|parents?)\b/;
  var SITES = [["hn", /\bhacker ?news\b|\bhn\b/], ["bluesky", /\bblue ?sky\b|\bbsky\b/]];
  var ELSEWHERE = [["Reddit", /\breddit\b/], ["X", /\btwitter\b/], ["LinkedIn", /\blinkedin\b/], ["Facebook", /\bfacebook\b/], ["Instagram", /\binstagram\b/],
    ["TikTok", /\btiktok\b/], ["YouTube", /\byoutube\b/], ["Mastodon", /\bmastodon\b/]];
  var LOSING = /\blosing (popularity|support|trust|ground|steam|favou?r|faith|$)/;      // not "losing their jobs"
  var PEOPLE = /\b(public|people|everyone|everybody|others|experts?|engineers?|developers?|programmers?|scientists?|researchers?|journalists?|media|press|investors?|critics?|users?)\b/;

  function found(words, text) {
    var hits = [];
    words.forEach(function (w) { var m = w[1].exec(text); if (m) hits.push({ id: w[0], at: m.index }); });
    return hits.sort(function (a, b) { return a.at - b.at; }).map(function (h) { return h.id; });
  }
  function portion(text) {
    var m = /(\d{1,2})(\.\d+)? ?(%|percent\b)|\bhalf\b|\ba quarter\b|\ba third\b/.exec(text);
    if (!m) return null;
    return { at: m.index, value: m[1] ? Math.min(99, Math.max(1, +m[1])) : /half/.test(m[0]) ? 50 : /quarter/.test(m[0]) ? 25 : 33 };
  }
  // Two labels can only be compared when a post gets one or the other. Swaps in the nearest pair that can be, or null.
  function pair(a, b, text) {
    var fear = function (x, y) { return x !== "fear" ? x : FIELD[y] === "frame" ? "doom" : FIELD[y] === "stance" ? "skeptic" : "negative"; };
    a = fear(a, b); b = fear(b, a);
    if (FIELD[a] === FIELD[b]) return a === b ? null : [a, b];
    var to = FIELD[a] === "stance" || FIELD[b] === "stance" ? { negative: "skeptic", doom: "skeptic", positive: "booster", utopia: "booster" } :
      /\bdoom/.test(text) ? { positive: "utopia" } : { doom: "negative", utopia: "positive" };
    a = to[a] || a; b = to[b] || b;
    return FIELD[a] === FIELD[b] && a !== b ? [a, b] : null;
  }
  // Turns a sentence into a claim, or says why it can't: {claim} or {problem}.
  function parse(raw) {
    var text = " " + raw.toLowerCase().replace(/[’‘]/g, "'").replace(/[^\w\s'%.-]/g, " ").replace(/\.(\s|$)/g, " ").replace(/\s+/g, " ") + " ";
    var no = function (why) { return { problem: why }; }, sites = found(SITES, text), m;
    if (found(ELSEWHERE, text).length) return no("We don't collect posts from " + found(ELSEWHERE, text)[0] + ". This site reads Bluesky and Hacker News.");
    if (sites.length > 1) return no("One claim can't set the two sites against each other yet. Name one of them, then switch the source in the sentence below.");
    SITES.forEach(function (site) { text = text.replace(site[1], " "); });
    if (/\bthe (most|least|worst|best|biggest)\b(?! part)/.test(text)) return no("We don't rank topics. Set two against each other, like “Grok is more hated than ChatGPT”.");
    text = text.replace(/\b(looks?|feels?|sounds?|seems?|things|companies|tools) like\b/g, " ").replace(/\bprefers? (.+?) (to|over) /, "like $1 more than ");

    // What stands before and after "than" or "outnumber". "More than 30% of ..." has no other side.
    var cut = /\bthan\b|\bvs\.?\s|\bversus\b|\bcompared (to|with)\b|\boutnumber\w*|\boutweigh\w*/.exec(text);
    var left = cut ? text.slice(0, cut.index) : text, right = cut ? text.slice(cut.index + cut[0].length) : "", part = portion(cut ? right : text);
    if (part && cut && !/^\s*(about |around |roughly )?$/.test(right.slice(0, part.at))) part = null;
    if (part || /\b(think|thought|realize|admit|expect\w*|assume|believe|imagine)\b/.test(right)) { left = text; right = ""; }
    if (/ai[- ]generated/.test(text) || /\bslop\b/.test(text)) { left = left.replace(/ai[- ]generated/g, "slop"); right = right.replace(/ai[- ]generated/g, "slop"); }

    var subjects = found(SUBJECT_WORDS, left), others = found(SUBJECT_WORDS, right);
    var strong = function (t) { var all = found(MEASURE_WORDS, t), top = all.filter(function (x) { return MILD.indexOf(x) < 0; }); return top.length ? top : all; };
    var measure = strong(left)[0], other = strong(right)[0], subject = subjects[0] || (measure && other && others[0]) || "all", against, days = 30;
    if (!measure && PLACES[subject]) { measure = found(PLACES[subject], left)[0]; other = measure && found(PLACES[subject], right)[0]; }
    else if (FIELD[measure] === "stance") subject = "bubble";
    var place = measure && !FIELD[measure] && measure !== "fear";

    if (!subjects.length && subject === "all" && (m = UNTRACKED.exec(left)) || right && !others.length && !other && (m = UNTRACKED.exec(right)))
      return no("We don't track “" + m[1] + "” on its own, so there's no honest answer here. Pick from the topics in the sentence below.");
    if (!measure) return no(/\b(talk\w*|care|posts?|buzz|attention) (more|less)\b|\b(more|less) (talk|buzz|attention|posts?)\b|\bdying\b/.test(text) ?
      "We can't say how much people talk about something, because the sources cap how many posts we get. We measure how they talk: negative, positive, doom and so on." :
      "We couldn't find a mood in that. We measure how posts talk about AI, so try something like “people hate data centers” or “skeptics outnumber boosters”.");

    var fewer = /\b(less|fewer|lower|rarely|hardly|nobody|no one|falling|fell|declin\w+|decreas\w+|dropp\w+|shrink\w+|fading)\b/.test(text) || LOSING.test(text);
    var negated = /\b(not|isn't|aren't|don't|doesn't|never|no longer)\b/.test(text);
    var trend = /\b(getting|got|becoming|turning|turned|growing|grew|rising|rose|falling|fell|declin\w+|decreas\w+|increas\w+|dropp\w+|shrink\w+|fading|souring|warming|cooling|improving|worsening)\b/.test(text) || LOSING.test(text) ||
      /\b(before|ever|last (week|month)|usual|earlier|used to|ago)\b/.test(right);
    var week = /\b(this|past|last) week\b|\blately\b|\brecently\b/.test(text), month = /\b(this|past|last) month\b/.test(text);
    if (part) against = "share:" + part.value;
    else if (right && place) { if (!other) return no("We couldn't find the second half of that comparison. Pick it in the sentence below."); against = "measure:" + other; }
    else if (right && other && (!others.length || !subjects.length)) {
      var both = pair(measure, other, text);
      if (!both) return no("Those are two different kinds of label, and every post gets one of each. Compare negative with positive, or doom with everyday use.");
      measure = both[0]; against = "measure:" + both[1];
      if (FIELD[measure] === "stance") subject = "bubble";
    } else if (right && others.length && others[0] !== subject) against = "topic:" + others[0];
    else if (right && subject !== "all" && /^\s*(other |the rest of |all )?ai\b/.test(right)) against = "topic:all";
    else if (trend) { against = "before"; days = month ? 30 : 7; }
    else if (right) return no(PEOPLE.test(right) ? "We can't tell who is posting, so groups of people can't be compared here." :
      "We only collect posts about AI, so there's nothing to compare that with. Pick the other side in the sentence below.");
    else { against = /\bnobody\b|\bno one\b|\bhardly\b|\brarely\b/.test(text) ? "share:10" : "share:50"; days = week ? 7 : 30; }
    if (measure === "fear") measure = ["ai_jobs", "data_centers", "ai_startups", "bubble", "slop"].indexOf(subject) < 0 ? "doom" : "negative";
    return { claim: { measure: measure, subject: subject, more: fewer === negated, against: against, days: days, source: sites[0] || "any" } };
  }

  // ---------------------------------------------------------------- the answer in words
  // One decimal, rounded as Python does: an exact tie goes to the even digit (1.25 is 1.2), where toFixed goes up.
  var one = function (v) {
    var x = v * 100, low = Math.floor(x * 10);
    return Math.abs(x * 4 % 2) === 1 ? ((low % 2 ? low + 1 : low) / 10).toFixed(1) : x.toFixed(1);
  };
  var pct = function (v) { return one(v) + "%"; };
  // A yes or no has to hold by both readers' labels. When ours are clear and the second reader's aren't, it is
  // a lean if the two together still point that way.
  function shown(r) {
    if (!r.labels_matter) return r.verdict;
    var leans = Math.abs(r.reread.value) <= r.reread.margin && (r.d.value + r.reread.value) * r.d.value > 0;
    return leans ? "leans-" + r.verdict : "unclear";
  }
  function sentence(tab, c, r) {
    var g = c.against.split(":"), m = tab.measures, s = tab.subjects;
    var start = m[c.measure].name + " made up " + pct(r.a.value) + " of " + s[c.subject].say;
    var end = " The gap is " + one(Math.abs(r.d.value)) + " points, give or take " + one(r.d.margin) + ".";
    if (g[0] === "topic") return start + " and " + pct(r.b.value) + " of " + s[g[1]].say + "." + end;
    if (g[0] === "before") return start + ", against " + pct(r.b.value) + " in the period before." + end;
    if (g[0] === "measure") return start + ", against " + pct(r.b.value) + " for " + m[g[1]].name.toLowerCase() + "." + end;
    return start + ", give or take " + one(r.a.margin) + " points. The claim needs " + (c.more ? "more" : "less") + " than " + g[1] + "%.";
  }

  function aside(c, r) {
    var g = c.against.split(":"), e = r.reread, size = one(Math.abs(e.value)), margin = ", give or take " + one(e.margin);
    var what = g[0] === "share" ? "puts the share at " + pct(e.value + g[1] / 100) + margin :
      size === "0.0" ? "finds no gap" + margin + " points" :
      "puts the gap at " + size + " points" + (e.value * r.d.value >= 0 ? "" : " the other way") + margin;
    return "A second AI reader " + what + ", so " + (/^leans/.test(shown(r)) ? "we call it a lean." : "it's too close to call.");
  }

  // ---------------------------------------------------------------- links to a claim
  function slug(c) { return [c.measure, c.subject, c.more ? "more" : "less", c.against, c.days, c.source || "any"].join("/"); }
  function unslug(tab, text) {
    var p = text.replace(/^#/, "").split("/");
    if (p.length !== 6 || !tab.subjects[p[1]] || tab.subjects[p[1]].measures.indexOf(p[0]) < 0) return null;
    var c = { measure: p[0], subject: p[1], more: p[2] !== "less", against: p[3], days: +p[4], source: p[5] };
    return valid(tab, c) ? c : null;
  }
  function valid(tab, c) {
    var g = c.against.split(":"), s = tab.subjects[c.subject];
    if ([0, 7, 30].indexOf(c.days) < 0 || ["any", "bluesky", "hn"].indexOf(c.source) < 0) return false;
    if (g[0] === "topic") return !!tab.subjects[g[1]] && g[1] !== c.subject && tab.subjects[g[1]].measures.indexOf(c.measure) >= 0;
    if (g[0] === "measure") return g[1] !== c.measure && s.measures.indexOf(g[1]) >= 0 && tab.measures[g[1]].field === tab.measures[c.measure].field;
    if (g[0] === "share") return +g[1] > 0 && +g[1] < 100;
    return g[0] === "before" && c.days > 0;
  }

  var api = { test: test, parse: parse, slug: slug, unslug: unslug, valid: valid, shown: shown, sentence: sentence, aside: aside, one: one };
  if (typeof module !== "undefined" && module.exports) { module.exports = api; return; }

  // ---------------------------------------------------------------- the page
  var $ = function (id) { return document.getElementById(id); };
  function el(tag, attrs, kids) {
    var svg = /^(svg|line|circle|rect|text|polyline|path)$/.test(tag);
    var n = svg ? document.createElementNS("http://www.w3.org/2000/svg", tag) : document.createElement(tag);
    Object.keys(attrs || {}).forEach(function (k) { n.setAttribute(k, attrs[k]); });
    [].concat(kids == null ? [] : kids).forEach(function (c) { n.append(c); });
    return n;
  }
  var fmtDay = function (iso) {
    return new Date(iso + "T00:00:00Z").toLocaleDateString("en-US", { month: "short", day: "numeric", timeZone: "UTC" });
  };
  var VERDICTS = { yes: "Yes", no: "No", unclear: "Too close to call", none: "Not enough posts", "leans-yes": "Leans yes", "leans-no": "Leans no" };
  var CHECK = { yes: "Yes", no: "No", unclear: "Too close to call", none: "Too few posts" };
  var COMPANIES = ["openai", "anthropic", "google_gemini", "meta_ai", "xai_grok"];

  function sideNames(tab, c) {
    var g = c.against.split(":"), s = tab.subjects;
    if (g[0] === "topic") return [s[c.subject].name, s[g[1]].name];
    if (g[0] === "before") return [c.days + " days to " + fmtDay(span(tab, c.days)[1]), "The " + c.days + " days before"];
    if (g[0] === "measure") return [tab.measures[c.measure].name, tab.measures[g[1]].name];
    return [tab.measures[c.measure].name, "The line: " + g[1] + "%"];
  }
  function intervalChart(names, sides, line) {
    var top = Math.min(1, Math.ceil(Math.max.apply(null, sides.map(function (s) { return s.value + s.margin; }).concat([line || 0])) * 10 + 0.3) / 10);
    function draw(w, left, cls) {
      var x = function (v) { return left + (w - left - 60) * Math.max(0, v) / top; };
      var h = sides.length * 44 + 28, g = el("svg", { viewBox: "0 0 " + w + " " + h, "aria-hidden": "true", "class": cls });
      [0, top / 2, top].forEach(function (t) {
        g.append(el("line", { x1: x(t), x2: x(t), y1: 4, y2: h - 22, "class": "grid" }),
          el("text", { x: x(t), y: h - 6, "class": "tick", "text-anchor": "middle" }, Math.round(t * 100) + "%"));
      });
      if (line) g.append(el("line", { x1: x(line), x2: x(line), y1: 4, y2: h - 22, "class": "ref" }));
      sides.forEach(function (s, i) {
        var y = 26 + i * 44, c = i ? "c-grey" : "c-accent", end = x(s.value + s.margin) + 10;
        var start = x(s.value - s.margin) - 10, before = line && x(line) > end - 6 && x(line) < end + 54 && start - 54 > left;   // the line would cross the number
        g.append(el("text", { x: 0, y: left ? y + 5 : y - 10, "class": "lab" + (i ? "" : " hot") }, names[i]),
          el("line", { x1: x(s.value - s.margin), x2: x(s.value + s.margin), y1: y, y2: y, "class": "whisker " + c }),
          el("circle", { cx: x(s.value), cy: y, r: 6, "class": "dot " + c }),
          el("text", { x: before ? start : end, y: y + 5, "class": "lab" + (i ? "" : " hot"), "text-anchor": before ? "end" : "start" }, pct(s.value)));
      });
      return g;
    }
    return el("figure", { "class": "chart", role: "img", "aria-label": names.map(function (n, i) { return n + " " + (sides[i] ? pct(sides[i].value) : ""); }).join(", ") },
      [el("div", { "class": "wide" }, draw(680, 190)), el("div", { "class": "narrow" }, draw(360, 0))]);
  }

  var posts = {}, page = 0;
  function showPosts(tab, c, box) {
    var load = posts[c.subject] ? Promise.resolve(posts[c.subject]) :
      fetch("/data/posts/" + c.subject + ".json").then(function (r) { if (!r.ok) throw r; return r.json(); });
    load.then(function (all) {
      posts[c.subject] = all;
      var win = span(tab, c.days), pick = all.filter(function (p) {
        var d = tab.days[p[0]];
        return d >= win[0] && d <= win[1] && p[3].indexOf(c.measure) >= 0 && (c.source === "any" || p[1] === c.source);
      });
      box.textContent = "";
      if (!pick.length) { box.append(el("p", { "class": "small" }, "No recent posts with this label in the sample.")); return; }
      var step = Math.max(1, Math.floor(pick.length / 8)), list = el("ul", { "class": "post-list" });
      for (var i = 0; i < Math.min(8, pick.length); i++) {
        var p = pick[(i * step + page) % pick.length], names = { hn: "Hacker News", bluesky: "Bluesky", gdelt: "News" };
        if (!/^https?:\/\//.test(p[2])) continue;
        list.append(el("li", {}, [el("a", { href: p[2], target: "_blank", rel: "nofollow noopener noreferrer" }, names[p[1]] + ", " + fmtDay(tab.days[p[0]])),
          " " + p[3].map(function (m) { return tab.measures[m].name.replace(/ posts$| framing$/, "").toLowerCase(); }).join(", ")]));
      }
      var again = el("button", { type: "button", "class": "quiet-button" }, "Show other posts");
      again.addEventListener("click", function () { page += 1; showPosts(tab, c, box); });
      box.append(el("p", { "class": "small" }, "A spread of posts we labeled " + tab.measures[c.measure].name.toLowerCase().replace(/ posts$/, "") +
        ". They open on the original site, unfiltered. Disagree with a label? That is the point of showing them."), list);
      if (pick.length > 8) box.append(again);
    }).catch(function () { box.textContent = "The post links didn't load. Try again in a moment."; });
  }

  function render(tab, c) {
    var r = test(tab, c), box = $("result"), win = span(tab, c.days);
    box.textContent = "";
    box.append(el("p", { "class": "verdict verdict-" + shown(r) }, VERDICTS[shown(r)]));
    if (r.verdict === "none") {
      box.append(el("p", {}, "This needs at least " + tab.min_posts + " labeled posts on each side, over four or more days" +
        (c.against === "before" && c.days === 30 ? ", and there isn't a full earlier month yet. Try the past 7 days." : ". Try a longer period or all sources.")));
      return;
    }
    box.append(el("p", { "class": "answer" }, sentence(tab, c, r)));
    if (r.verdict === "unclear") box.append(el("p", {}, "That gap could be chance. With this many posts, a real difference smaller than about " + one(r.d.margin) + " points can't be seen."));
    var f = audited(tab, c.subject, c.measure);
    if (r.labels_matter) box.append(el("p", {}, [aside(c, r) + " ", el("a", { href: "/checks/#second-reader" }, "How we check the labels")]));
    if (r.flips.length) box.append(el("p", { "class": "callout" }, "The answer isn't the same everywhere: “" + r.flips.join("” and “") + "” points the other way."));
    box.append(intervalChart(sideNames(tab, c), c.against.indexOf("share") === 0 ? [r.a] : [r.a, r.b], c.against.indexOf("share") === 0 ? r.b.value : 0));
    box.append(el("p", { "class": "small" }, "Dots are shares; bars are 95% margins of error. " + fmtDay(win[0] < tab.days[0] ? tab.days[0] : win[0]) + " to " + fmtDay(win[1]) + ", " +
      (r.a.n + (/^(topic|before)/.test(c.against) ? r.b.n : 0)).toLocaleString("en-US") + " labeled posts." +
      (f ? " A second model gave the same label " + Math.round(f.agree * 100) + "% of the time (" + f.n + " posts)." : "")));
    var body = r.checks.map(function (k) {
      return el("tr", {}, [el("th", { scope: "row" }, k.name), el("td", {}, CHECK[k.verdict]),
        el("td", {}, k.d ? (k.d.value > 0 ? "+" : "−") + one(Math.abs(k.d.value)) + " ± " + one(k.d.margin) : "–")]);
    });
    box.append(el("h3", {}, "Does it hold up?"), el("div", { "class": "table-wrap" }, el("table", {}, [
      el("thead", {}, el("tr", {}, ["Same test on", "Answer", "Gap (points)"].map(function (t) { return el("th", { scope: "col" }, t); }))), el("tbody", {}, body)])));
    if (COMPANIES.indexOf(c.subject) >= 0) box.append(el("p", { "class": "small" }, "This is about how a company is discussed on two sites. It says nothing about how good its products are."));
    var links = el("div", { "class": "posts" }), open = el("button", { type: "button", "class": "quiet-button" }, "Read the posts behind this");
    open.addEventListener("click", function () { page = 0; showPosts(tab, c, links); open.remove(); });
    var copy = el("button", { type: "button", "class": "quiet-button" }, "Copy link");
    copy.addEventListener("click", function () {
      var done = function (t) { copy.textContent = t; };
      if (!navigator.clipboard) { done("Copy it from the address bar"); return; }
      navigator.clipboard.writeText(location.href).then(function () { done("Copied"); }, function () { done("Copy it from the address bar"); });
    });
    box.append(el("p", { "class": "actions" }, [open, copy]), links);
  }

  function options(select, groups, value) {
    select.textContent = "";
    groups.forEach(function (g) {
      var opts = g[1].map(function (o) { var n = el("option", { value: o[0] }, o[1]); if (o[0] === value) n.selected = true; return n; });
      if (g[0]) { var og = el("optgroup", { label: g[0] }); opts.forEach(function (o) { og.append(o); }); if (opts.length) select.append(og); }
      else opts.forEach(function (o) { select.append(o); });
    });
  }

  function start(tab) {
    var ids = ["measure", "subject", "more", "against", "days", "source"], pick = {}, state;
    ids.forEach(function (k) { pick[k] = $("c-" + k); });
    function fill(c) {
      var s = tab.subjects, m = tab.measures, ms = s[c.subject].measures;
      if (ms.indexOf(c.measure) < 0) c.measure = "negative";
      options(pick.subject, [["", Object.keys(s).map(function (k) { return [k, s[k].name]; })]], c.subject);
      options(pick.measure, [["Mood", ["negative", "positive", "neutral"]], ["Framing", ["doom", "utopia", "economic", "everyday", "regulation"]],
        ["Stance", ["skeptic", "booster", "analysis", "joke"]], ["What it's about", ["valuations", "capex", "jobs", "capabilities"]],
        ["Where the slop is", ["art", "feeds", "marketing", "code", "search", "support"]]].map(function (g) {
        return [g[0], g[1].filter(function (k) { return ms.indexOf(k) >= 0; }).map(function (k) { return [k, m[k].name]; })];
      }), c.measure);
      options(pick.more, [["", [["more", "more"], ["less", "less"]]]], c.more ? "more" : "less");
      var shares = [10, 25, 50, 75], given = /^share:(\d+)$/.exec(c.against);
      if (given && shares.indexOf(+given[1]) < 0) shares = shares.concat([+given[1]]).sort(function (a, b) { return a - b; });
      var groups = [["A fixed share", shares.map(function (n) { return ["share:" + n, n === 50 ? "half of it (50%)" : n + "% of it"]; })],
        ["Over time", c.days ? [["before", "in the " + c.days + " days before"]] : []],
        ["Another topic", Object.keys(s).filter(function (k) { return k !== c.subject && s[k].measures.indexOf(c.measure) >= 0; }).map(function (k) { return ["topic:" + k, "of " + s[k].say]; })],
        ["Another label, same posts", ms.filter(function (k) { return k !== c.measure && m[k].field === m[c.measure].field; }).map(function (k) { return ["measure:" + k, m[k].name.toLowerCase()]; })]];
      if (!valid(tab, c)) c.against = "share:50";
      options(pick.against, groups, c.against);
      options(pick.days, [["", [["7", "past 7 days"], ["30", "past 30 days"], ["0", "all days so far"]]]], String(c.days));
      options(pick.source, [["", [["any", "all sources"], ["bluesky", "Bluesky only"], ["hn", "Hacker News only"]]]], c.source);
    }
    function show(c, keep) {
      state = c; fill(c); render(tab, c);
      if (!keep) history.replaceState(null, "", "#" + slug(c));
      document.querySelectorAll("[data-claim]").forEach(function (a) { a.setAttribute("aria-current", a.dataset.claim === slug(c) ? "true" : "false"); });
    }
    ids.forEach(function (k) {
      pick[k].addEventListener("change", function () {
        show({ measure: pick.measure.value, subject: pick.subject.value, more: pick.more.value === "more", against: pick.against.value, days: +pick.days.value, source: pick.source.value });
        $("reading").textContent = "";
      });
    });
    function ask(text) {
      var got = parse(text);
      $("reading").textContent = got.problem || "Read as the sentence below. Change any part of it if that isn't what you meant.";
      $("reading").className = got.problem ? "reading problem" : "reading";
      if (got.claim) show(got.claim);
    }
    $("ask").addEventListener("submit", function (e) { e.preventDefault(); if ($("claim-text").value.trim()) { ask($("claim-text").value); $("claim-text").blur(); $("reading").scrollIntoView({ block: "start" }); } });
    var usual = { measure: "negative", subject: "all", more: true, against: "share:50", days: 30, source: "any" };
    // The address holds the claim: #negative/agi/... (a tested claim) or #q=words (a typed one).
    function route(moved) {
      var hash = "", typed = /^#q=/.test(location.hash);
      try { hash = decodeURIComponent(location.hash); } catch (e) { typed = false; }
      if (typed) {
        if (!state) show(Object.assign({}, usual), true);
        $("claim-text").value = hash.slice(3);
        ask(hash.slice(3));
      } else {
        var c = unslug(tab, hash);
        if (state && (!c || slug(c) === slug(state))) return;
        $("reading").textContent = ""; $("claim-text").value = "";
        show(c || Object.assign({}, usual), true);
      }
      // Coming from a link or the home page: go straight to the answer.
      if (moved || typed || location.hash.length > 1) $(typed ? "reading" : "result").scrollIntoView({ block: "start" });
    }
    window.addEventListener("hashchange", function () { route(true); });
    $("tester").hidden = false;
    $("loading").hidden = true;
    route(false);
  }

  document.addEventListener("DOMContentLoaded", function () {
    var home = $("home-ask");
    if (home) {
      home.hidden = false;
      home.addEventListener("submit", function (e) {
        e.preventDefault();
        var v = $("claim-text").value.trim();
        location.href = "/claims/" + (v ? "#q=" + encodeURIComponent(v) : "");
      });
    }
    if (!$("tester")) return;
    fetch("/data/claims.json").then(function (r) { if (!r.ok) throw r; return r.json(); }).then(function (tab) {
      if (!tab.days.length) throw new Error("no data");
      start(tab);
    }).catch(function () { $("loading").textContent = "The live tester didn't load. The nightly answers below still stand."; });
  });
})(this);
