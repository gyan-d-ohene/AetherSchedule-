/*!
 * AetherSchedule — embeddable booking widget loader.
 * Plain vanilla JS, no build step, no dependencies.
 *
 * ═══════════════════════════════════════════════════════════════════
 *  Drop-in usage — paste right before </body> of any website:
 *
 *    <script
 *      src="https://your-aether-host.example/widget.js"
 *      data-org="acme"                (required)  org slug        -> /book/{org}
 *      data-user="jane"               (optional)  member slug     -> /book/{org}/{user}
 *      data-event="intro-call"        (optional)  event type slug -> /book/{org}/{user}/{event}
 *                                                 (meaningful together with data-user)
 *      data-lang="en"                 (optional)  en | zh-hans | es | fr | de | ja
 *                                                 (default: visitor's browser language)
 *      data-label="Book a time"       (optional)  floating button label (default "Book now")
 *      data-color="#2563eb"           (optional)  button accent color
 *      data-concierge="1"             (optional)  AI Concierge tab powered by Aether X:
 *                                                 visitors type "Book a 30-min demo next
 *                                                 Tuesday afternoon" and pick a slot inline.
 *      defer
 *    ></script>
 * ═══════════════════════════════════════════════════════════════════
 *
 * What it does:
 *   1. Renders a floating round button (bottom-right).
 *   2. On click, opens the public booking page in an iframe overlay
 *      pointing at  {origin}/book/{org}[/{user}[/{event}]]?embed=1&lang={lang}.
 *   3. Listens for postMessage from the iframe — messages are only accepted
 *      when they come from THIS widget's origin AND this iframe's window
 *      (any other source is ignored):
 *        { type: "aether:widget-close" }               -> closes the overlay
 *        { type: "aether:booking-created", bookingId } -> closes + notifies hook
 *   4. If you need programmatic notification, define on the parent page:
 *        window.aetherWidgetOnBookingCreated = function (bookingId) { ... }
 *   5. Escape key or clicking the dark backdrop also closes the overlay.
 *
 * Concierge mode (data-concierge="1") talks to these PUBLIC endpoints from
 * the merchant page, cross-origin:
 *      GET  {origin}/api/v1/captcha/challenge
 *      POST {origin}/api/v1/public/bookings
 *      POST {origin}/api/v1/public/aether-x/concierge
 * They are public, but browser calls from a merchant origin are still subject
 * to the backend's CORS policy: the operator must allowlist the merchant
 * site's origin in the API's CORS configuration, otherwise those fetches fail
 * in the browser. There is deliberately no server-side proxy in this file.
 */
(function () {
  "use strict";

  // Locate our own <script> tag (works with `defer` and async injection).
  var script = document.currentScript;
  if (!script) {
    var scripts = document.getElementsByTagName("script");
    script = scripts[scripts.length - 1];
  }
  if (!script) return;

  var org = script.getAttribute("data-org");
  if (!org) return; // nothing to embed — bail out silently

  var user = script.getAttribute("data-user") || "";
  var event = script.getAttribute("data-event") || "";
  var color = script.getAttribute("data-color") || "#2563eb";
  var label = script.getAttribute("data-label") || "Book now";
  var concierge = script.getAttribute("data-concierge") === "1" || script.getAttribute("data-concierge") === "true";

  // Language: explicit data-lang wins, else map the browser language.
  var lang = script.getAttribute("data-lang") || "";
  if (!lang) {
    var nav = (navigator.language || "en").toLowerCase();
    if (nav.indexOf("zh") === 0) lang = "zh-hans";
    else if (nav.indexOf("es") === 0) lang = "es";
    else if (nav.indexOf("fr") === 0) lang = "fr";
    else if (nav.indexOf("de") === 0) lang = "de";
    else if (nav.indexOf("ja") === 0) lang = "ja";
    else lang = "en";
  }

  // Always load the widget from the host that served this script.
  var origin = new URL(script.src, window.location.href).origin;

  var path = "/book/" + encodeURIComponent(org);
  if (user) path += "/" + encodeURIComponent(user);
  if (event) path += "/" + encodeURIComponent(event);
  // Capture the merchant page origin so the booking page inside the iframe
  // can post its events back with an explicit targetOrigin (never "*").
  var iframeUrl = origin + path + "?embed=1&lang=" + encodeURIComponent(lang) +
    "&origin=" + encodeURIComponent(window.location.origin);

  /* ---------- floating button ---------- */

  var btn = document.createElement("button");
  btn.type = "button";
  btn.setAttribute("aria-label", label);
  btn.innerHTML =
    '<svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2" ' +
    'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' +
    '<rect x="3" y="4" width="18" height="18" rx="2"></rect>' +
    '<line x1="16" y1="2" x2="16" y2="6"></line>' +
    '<line x1="8" y1="2" x2="8" y2="6"></line>' +
    '<line x1="3" y1="10" x2="21" y2="10"></line>' +
    "</svg>" +
    '<span></span>';
  btn.querySelector("span").textContent = label;
  btn.style.cssText =
    "position:fixed;bottom:20px;right:20px;z-index:2147483000;display:inline-flex;align-items:center;gap:8px;" +
    "padding:12px 18px;border:0;border-radius:9999px;color:#fff;font:600 14px/1 inherit;cursor:pointer;" +
    "box-shadow:0 10px 30px rgba(0,0,0,.25);transition:transform .15s ease,opacity .15s ease;";
  btn.style.background = color;
  btn.addEventListener("mouseenter", function () {
    btn.style.transform = "scale(1.04)";
  });
  btn.addEventListener("mouseleave", function () {
    btn.style.transform = "scale(1)";
  });

  /* ---------- overlay + iframe ---------- */

  var overlay = document.createElement("div");
  overlay.style.cssText =
    "position:fixed;inset:0;z-index:2147483001;display:none;background:rgba(15,23,42,.55);" +
    "backdrop-filter:blur(2px);-webkit-backdrop-filter:blur(2px);";

  var frame = document.createElement("iframe");
  frame.src = iframeUrl;
  frame.title = label;
  frame.allow = "clipboard-write";
  frame.style.cssText =
    "position:absolute;right:16px;bottom:88px;width:min(420px,calc(100vw - 32px));" +
    "height:min(680px,calc(100vh - 120px));border:0;border-radius:16px;background:#fff;" +
    "box-shadow:0 24px 60px rgba(0,0,0,.35);";
  overlay.appendChild(frame);

  function open() {
    overlay.style.display = "block";
    btn.style.display = "none";
  }

  function close() {
    overlay.style.display = "none";
    btn.style.display = "";
  }

  btn.addEventListener("click", open);
  overlay.addEventListener("click", function (e) {
    if (e.target === overlay) close();
  });

  /* ---------- postMessage protocol ---------- */

  window.addEventListener("message", function (e) {
    // Only accept events from the Aether origin this widget was loaded from,
    // and only from OUR iframe's window — anything else is hostile or noise.
    if (!e || e.origin !== origin || !frame || e.source !== frame.contentWindow) return;
    var data = e.data;
    if (!data || typeof data !== "object") return;
    if (data.type === "aether:widget-close") {
      close();
    } else if (data.type === "aether:booking-created") {
      close();
      if (typeof window.aetherWidgetOnBookingCreated === "function") {
        try {
          window.aetherWidgetOnBookingCreated(data.bookingId);
        } catch (_) {
          /* host callback must never break the widget */
        }
      }
    }
  });

  window.addEventListener("keydown", function (e) {
    if (e.key === "Escape") close();
  });

  /* ---------- AI concierge tab (Aether X) ----------
   *
   * A secondary floating tab where website visitors type natural-language
   * requests ("Book a 30-min demo next Tuesday afternoon") and get matched
   * to the right host + slot inline, then confirm the booking in the same
   * panel. Powered by POST /api/v1/public/aether-x/concierge.
   */

  var conciergeBtn, panel, log, input, sendBtn;

  function buildConcierge() {
    conciergeBtn = document.createElement("button");
    conciergeBtn.type = "button";
    conciergeBtn.setAttribute("aria-label", "AI concierge");
    conciergeBtn.innerHTML =
      '<svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2" ' +
      'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 3a7 7 0 0 1 7 7c0 1.9-.8 3.6-2 4.8V17a3 3 0 0 1-3 3h-4a3 3 0 0 1-3-3v-2.2A7 7 0 0 1 12 3z"></path>' +
      '<circle cx="9.5" cy="10" r="1" fill="currentColor" stroke="none"></circle><circle cx="14.5" cy="10" r="1" fill="currentColor" stroke="none"></circle></svg>' +
      "<span>Ask Aether</span>";
    conciergeBtn.style.cssText = btn.style.cssText;
    conciergeBtn.style.bottom = "76px";
    conciergeBtn.style.background = "#4f46e5";
    conciergeBtn.addEventListener("click", function () {
      panel.style.display = panel.style.display === "none" ? "flex" : "none";
    });

    panel = document.createElement("div");
    panel.style.cssText =
      "position:fixed;bottom:140px;right:20px;z-index:2147483002;display:none;flex-direction:column;" +
      "width:min(380px,calc(100vw - 32px));height:min(520px,calc(100vh - 200px));border-radius:16px;" +
      "background:#fff;color:#0f172a;box-shadow:0 24px 60px rgba(0,0,0,.35);overflow:hidden;font:400 14px/1.5 inherit;";

    var header = document.createElement("div");
    header.textContent = "Aether X · Concierge";
    header.style.cssText = "padding:12px 16px;background:#4f46e5;color:#fff;font-weight:600;";

    log = document.createElement("div");
    log.style.cssText = "flex:1;overflow-y:auto;padding:12px 16px;";

    input = document.createElement("input");
    input.type = "text";
    input.placeholder = "Book a 30-min demo next Tuesday afternoon";
    input.style.cssText = "flex:1;border:0;outline:none;padding:12px;font:inherit;";

    sendBtn = document.createElement("button");
    sendBtn.type = "button";
    sendBtn.textContent = "Send";
    sendBtn.style.cssText = "border:0;background:#4f46e5;color:#fff;font:600 13px/1 inherit;padding:0 18px;cursor:pointer;";

    var composer = document.createElement("div");
    composer.style.cssText = "display:flex;border-top:1px solid #e2e8f0;";
    composer.appendChild(input);
    composer.appendChild(sendBtn);

    panel.appendChild(header);
    panel.appendChild(log);
    panel.appendChild(composer);

    function bubble(text, mine) {
      var el = document.createElement("div");
      el.textContent = text;
      el.style.cssText = "max-width:85%;margin:6px 0;padding:8px 12px;border-radius:12px;" +
        (mine ? "background:#4f46e5;color:#fff;margin-left:auto;" : "background:#f1f5f9;");
      log.appendChild(el);
      log.scrollTop = log.scrollHeight;
      return el;
    }

    /* ALTCHA proof-of-work (open-source human check, https://altcha.org).
       Fetches a challenge from the backend and brute-forces sha256(salt+number)
       with a compact synchronous sha256 (chunked so the page stays responsive),
       then returns the base64 payload the server verifies. */
    var altchaSha256 = (function () {
      var K = [
        0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4, 0xab1c5ed5,
        0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3, 0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174,
        0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da,
        0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967,
        0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13, 0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85,
        0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070,
        0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3,
        0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208, 0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2,
      ];
      function utf8(str) {
        return unescape(encodeURIComponent(str));
      }
      return function (msg) {
        msg = utf8(msg);
        var H = [0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a, 0x510e527f, 0x9b05688c, 0x1f83d9ab, 0x5be0cd19];
        var len = msg.length, bitLen = len * 8;
        msg += String.fromCharCode(0x80);
        while (msg.length % 64 !== 56) msg += String.fromCharCode(0);
        for (var i = 7; i >= 0; i--) msg += String.fromCharCode((bitLen / Math.pow(2, i * 8)) & 0xff);
        var w = new Array(64);
        for (var block = 0; block < msg.length; block += 64) {
          for (var j = 0; j < 16; j++) {
            w[j] = (msg.charCodeAt(block + j * 4) << 24) | (msg.charCodeAt(block + j * 4 + 1) << 16) |
                   (msg.charCodeAt(block + j * 4 + 2) << 8) | msg.charCodeAt(block + j * 4 + 3);
          }
          for (var t = 16; t < 64; t++) {
            var s0 = ((w[t-15] >>> 7) | (w[t-15] << 25)) ^ ((w[t-15] >>> 18) | (w[t-15] << 14)) ^ (w[t-15] >>> 3);
            var s1 = ((w[t-2] >>> 17) | (w[t-2] << 15)) ^ ((w[t-2] >>> 19) | (w[t-2] << 13)) ^ (w[t-2] >>> 10);
            w[t] = (w[t-16] + s0 + w[t-7] + s1) | 0;
          }
          var a = H[0], b = H[1], c = H[2], d = H[3], e = H[4], f = H[5], g = H[6], h = H[7];
          for (var t2 = 0; t2 < 64; t2++) {
            var S1 = ((e >>> 6) | (e << 26)) ^ ((e >>> 11) | (e << 21)) ^ ((e >>> 25) | (e << 7));
            var ch = (e & f) ^ (~e & g);
            var temp1 = (h + S1 + ch + K[t2] + w[t2]) | 0;
            var S0 = ((a >>> 2) | (a << 30)) ^ ((a >>> 13) | (a << 19)) ^ ((a >>> 22) | (a << 10));
            var maj = (a & b) ^ (a & c) ^ (b & c);
            var temp2 = (S0 + maj) | 0;
            h = g; g = f; f = e; e = (d + temp1) | 0;
            d = c; c = b; b = a; a = (temp1 + temp2) | 0;
          }
          H[0] = (H[0] + a) | 0; H[1] = (H[1] + b) | 0; H[2] = (H[2] + c) | 0; H[3] = (H[3] + d) | 0;
          H[4] = (H[4] + e) | 0; H[5] = (H[5] + f) | 0; H[6] = (H[6] + g) | 0; H[7] = (H[7] + h) | 0;
        }
        var out = "";
        for (var k = 0; k < 8; k++) out += ("00000000" + ((H[k] >>> 0).toString(16))).slice(-8);
        return out;
      };
    })();

    function altchaSolve() {
      return fetch(origin + "/api/v1/captcha/challenge")
        .then(function (r) { return r.json(); })
        .then(function (ch) {
          return new Promise(function (resolve, reject) {
            var salt = ch.salt, target = ch.challenge, n = 0;
            var t0 = Date.now();
            (function step() {
              var deadline = n + 20000; // chunk of 20k hashes per tick
              while (n < deadline) {
                if (altchaSha256(salt + n) === target) {
                  var payload = {
                    algorithm: ch.algorithm,
                    challenge: ch.challenge,
                    salt: ch.salt,
                    signature: ch.signature,
                    maxnumber: ch.maxnumber,
                    number: n,
                    took: Date.now() - t0,
                  };
                  resolve(btoa(JSON.stringify(payload)));
                  return;
                }
                n++;
              }
              if (n > ch.maxnumber) { reject(new Error("altcha failed")); return; }
              setTimeout(step, 0);
            })();
          });
        });
    }

    function pickSlot(slot, eventTypeId) {
      bubble(slot.start_local || slot.start, false);
      var go = document.createElement("button");
      go.type = "button";
      go.textContent = "Book this time";
      go.style.cssText = "border:0;background:#10b981;color:#fff;font:600 13px/1 inherit;padding:10px 14px;border-radius:9999px;cursor:pointer;margin:6px 0;";
      go.addEventListener("click", function () {
        var name = window.prompt("Your name");
        var email = window.prompt("Your email");
        if (!name || !email) return;
        go.disabled = true;
        go.textContent = "Verifying…";
        altchaSolve()
          .then(function (altcha) {
            go.textContent = "Booking…";
            return fetch(origin + "/api/v1/public/bookings", {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({
                org_slug: org,
                event_type_id: eventTypeId,
                start: slot.start,
                attendee: { name: name, email: email, timezone: Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC" },
                altcha: altcha,
              }),
            });
          })
          .then(function (r) { return r.json(); })
          .then(function (data) {
            if (data && data.booking) {
              bubble("Done! Check " + email + " for the confirmation.", true);
              if (typeof window.aetherWidgetOnBookingCreated === "function") {
                window.aetherWidgetOnBookingCreated(data.booking.id);
              }
            } else {
              bubble((data && data.error && data.error.message) || "That slot was just taken — pick another one.", false);
              go.disabled = false;
              go.textContent = "Book this time";
            }
          })
          .catch(function () {
            bubble("Network hiccup — try again in a moment.", false);
            go.disabled = false;
            go.textContent = "Book this time";
          });
      });
      log.appendChild(go);
      log.scrollTop = log.scrollHeight;
    }

    function ask() {
      var text = input.value.trim();
      if (!text) return;
      input.value = "";
      bubble(text, true);
      var thinking = bubble("Thinking…", false);
      fetch(origin + "/api/v1/public/aether-x/concierge", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ org_slug: org, message: text }),
      })
        .then(function (r) { return r.json(); })
        .then(function (data) {
          thinking.remove();
          if (data && data.error) {
            bubble(data.error.message || "Concierge unavailable right now.", false);
            return;
          }
          if (data && data.clarify) {
            bubble(data.message || "Which kind of meeting?", false);
            (data.event_types || []).forEach(function (et) {
              bubble("• " + et.name + " (" + et.duration_minutes + " min)", false);
            });
            return;
          }
          if (data && data.message) bubble(data.message, false);
          var etId = data && data.event_type && data.event_type.id;
          (data && data.slots ? data.slots : []).slice(0, 3).forEach(function (slot) {
            pickSlot(slot, etId);
          });
          if (!data || !(data.slots || []).length) bubble("No open slots that day — try another wording.", false);
        })
        .catch(function () {
          thinking.remove();
          bubble("Concierge unavailable right now.", false);
        });
    }

    sendBtn.addEventListener("click", ask);
    input.addEventListener("keydown", function (e) {
      if (e.key === "Enter") ask();
    });
    bubble("Hi! Tell me what you need — I'll find a time.", false);
  }

  /* ---------- mount ---------- */

  function mount() {
    document.body.appendChild(overlay);
    document.body.appendChild(btn);
    if (concierge) {
      buildConcierge();
      document.body.appendChild(panel);
      document.body.appendChild(conciergeBtn);
    }
  }


  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", mount);
  } else {
    mount();
  }
})();
