// Copy-to-clipboard for trace IDs, a filter on the index cards, and an in-browser SHA-256 check of each
// card file against demo-cards.sha256 (Web Crypto). Only same-folder files are fetched.
document.addEventListener("click", function (e) {
  var b = e.target.closest("[data-copy]");
  if (!b) return;
  var t = b.getAttribute("data-copy");
  if (navigator.clipboard) navigator.clipboard.writeText(t);
  var old = b.getAttribute("data-label") || b.textContent;
  b.setAttribute("data-label", old);
  b.textContent = "copied";
  setTimeout(function () { b.textContent = old; }, 1200);
});
var f = document.getElementById("filter");
if (f) f.addEventListener("input", function () {
  var q = f.value.toLowerCase();
  document.querySelectorAll("#prs li").forEach(function (r) {
    r.hidden = q && r.textContent.toLowerCase().indexOf(q) < 0;
  });
});

function hex(buf) {
  return Array.prototype.map.call(new Uint8Array(buf), function (b) { return ("0" + b.toString(16)).slice(-2); }).join("");
}
function golden(url) {
  return fetch(url).then(function (r) { if (!r.ok) throw new Error("no golden file"); return r.text(); }).then(function (t) {
    var m = {};
    t.split("\n").forEach(function (l) { var p = l.trim().split(/\s+/); if (p.length === 2) m[p[1]] = p[0]; });
    return m;
  });
}
function check(base, name, want) {
  return fetch(base + name).then(function (r) { return r.arrayBuffer(); })
    .then(function (b) { return crypto.subtle.digest("SHA-256", b); })
    .then(function (d) { var got = hex(d); return { name: name, got: got, ok: !!want && got === want }; });
}
function mark(el, ok, text) {
  el.classList.remove("pass", "fail", "na"); el.classList.add(ok === null ? "na" : ok ? "pass" : "fail"); el.textContent = text;
}
document.querySelectorAll(".hashcheck").forEach(function (el) {
  var url = el.getAttribute("data-golden");
  var base = url.slice(0, url.lastIndexOf("/") + 1);
  // Web Crypto exists only in secure contexts (https, localhost); elsewhere the check cannot run, which is not a failure.
  if (!(window.crypto && crypto.subtle)) { mark(el, null, "Hash check needs https or localhost; run `make verify` instead."); return; }
  golden(url).then(function (m) {
    var card = el.getAttribute("data-card");
    if (card) {
      return check(base, card, m[card]).then(function (r) {
        mark(el, r.ok, r.ok ? "PASS: SHA-256 of " + card + " matches demo-cards.sha256 (" + r.got.slice(0, 16) + "…)."
          : "FAIL: SHA-256 of " + card + " is " + r.got.slice(0, 16) + "…, which is not the recorded hash.");
      });
    }
    var items = Array.prototype.slice.call(document.querySelectorAll("#prs li[data-card]"));
    return Promise.all(items.map(function (li) {
      var n = li.getAttribute("data-card");
      return check(base, n, m[n]).then(function (r) {
        var h = li.querySelector(".hash"); if (h) mark(h, r.ok, r.ok ? "hash PASS" : "hash FAIL"); return r.ok;
      });
    })).then(function (oks) {
      var good = oks.filter(Boolean).length;
      mark(el, good === oks.length && good > 0, (good === oks.length ? "PASS: " : "FAIL: ") + good + " of " + oks.length +
        " cards match demo-cards.sha256 (SHA-256 computed in your browser).");
    });
  }).catch(function (e) { mark(el, false, "FAIL: could not run the hash check (" + e.message + ")."); });
});
