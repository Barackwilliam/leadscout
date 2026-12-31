/* Salamu ya Mwaka Mpya 2027: fataki na ujumbe mfupi juu ya ukurasa, mara moja kwa kila kikao cha kivinjari.
   Template inapakia faili hili tarehe 1 hadi 7 Januari 2027 tu (saa za Dar es Salaam); ukaguzi ulio hapa chini ni akiba,
   kwa hiyo ukurasa ulioachwa wazi unaacha kuionyesha siku ikiisha. Hakuna maktaba: canvas moja na CSS kidogo.
   Rangi, jina na ujumbe vinatoka kwenye data-ny-* za tag ya <script>. */
(function () {
  var START = Date.UTC(2026, 11, 31, 21, 0, 0);        // 1 Jan 2027 00:00 EAT
  var END = Date.UTC(2027, 0, 7, 21, 0, 0);            // 8 Jan 2027 00:00 EAT (wiki 1)
  var now = Date.now();
  if (now < START || now >= END) return;
  var tag = document.querySelector("script[data-ny-name]");
  var d = (tag && tag.dataset) || {};
  var NAME = d.nyName || "JamiiTek";
  var KEY = "ny-2027";
  try { if (sessionStorage.getItem(KEY)) return; sessionStorage.setItem(KEY, "1"); } catch (e) {}

  var DEEP = d.nyDeep || "10,34,69", INK = d.nyInk || "#0A2245", GOLD = d.nyGold || "#F5A623", BTN = d.nyBtn || "linear-gradient(135deg,#FFB547,#F28C1B)", KICK = d.nyKick || "#1B4C8C";
  var T = {
    sw: { t: "Heri ya Mwaka Mpya", p: d.nySw || (NAME + " inakutakia mwaka wa mafanikio, afya na baraka."), b: "Karibu", c: "Funga" },
    en: { t: "Happy New Year", p: d.nyEn || (NAME + " wishes you a year of success, health and blessings."), b: "Continue", c: "Close" }
  };
  var lang = (d.nyLang || document.documentElement.lang || "sw").slice(0, 2).toLowerCase(), s = T[lang] || T.sw;
  var still = window.matchMedia && matchMedia("(prefers-reduced-motion: reduce)").matches;

  var css = document.createElement("style");
  css.textContent =
    ".ny{position:fixed;inset:0;z-index:2147483000;display:flex;align-items:center;justify-content:center;padding:20px;box-sizing:border-box;" +
    "background:radial-gradient(ellipse at center,rgba(" + DEEP + ",.86),rgba(2,6,16,.95));opacity:0;transition:opacity .5s ease}" +
    ".ny.on{opacity:1}.ny canvas{position:absolute;inset:0;width:100%;height:100%;pointer-events:none}" +
    ".ny-card{position:relative;box-sizing:border-box;width:min(420px,100%);text-align:center;padding:30px 26px 26px;border-radius:24px;background:linear-gradient(160deg,#ffffff,#f3f7fd);" +
    "border:2px solid " + GOLD + ";box-shadow:0 0 0 6px rgba(245,166,35,.18),0 30px 70px rgba(0,0,0,.45);transform:scale(.9) translateY(14px);transition:transform .6s cubic-bezier(.2,.9,.3,1.3)}" +
    ".ny.on .ny-card{transform:none}" +
    ".ny-x{position:absolute;top:10px;right:10px;width:36px;height:36px;border:0;border-radius:50%;background:#eef1f6;color:#333;font:400 24px/36px system-ui,sans-serif;cursor:pointer;padding:0}" +
    ".ny-x:hover{background:#e1e6ee}" +
    ".ny-k{display:block;color:" + KICK + ";font:700 12px/1 system-ui,-apple-system,'Segoe UI',sans-serif;letter-spacing:.18em;text-transform:uppercase}" +
    ".ny-t{margin:12px 0 0;color:" + INK + ";font:700 30px/1.15 Georgia,'Times New Roman',serif}" +
    ".ny-y{display:block;margin:4px 0 8px;font:800 72px/1 Georgia,'Times New Roman',serif;background:linear-gradient(90deg,#c97d00," + GOLD + ",#ffd36e," + GOLD + ");" +
    "-webkit-background-clip:text;background-clip:text;-webkit-text-fill-color:transparent;color:" + GOLD + "}" +
    ".ny-p{margin:0 0 20px;color:#3b3f48;font:500 15.5px/1.5 system-ui,-apple-system,'Segoe UI',sans-serif}" +
    ".ny-b{border:0;border-radius:999px;padding:13px 34px;background:" + BTN + ";color:#fff;font:700 15px/1 system-ui,-apple-system,'Segoe UI',sans-serif;" +
    "cursor:pointer;box-shadow:0 10px 22px rgba(0,0,0,.25)}.ny-b:hover{filter:brightness(1.12)}" +
    "@media(max-width:480px){.ny-t{font-size:25px}.ny-y{font-size:60px}.ny-card{padding:26px 20px 22px}}";
  document.head.appendChild(css);

  var box = document.createElement("div");
  box.className = "ny"; box.setAttribute("role", "dialog"); box.setAttribute("aria-modal", "true"); box.setAttribute("aria-label", s.t + " 2027");
  box.innerHTML = '<canvas></canvas><div class="ny-card"><button type="button" class="ny-x"></button>' +
    '<span class="ny-k"></span><h2 class="ny-t"></h2><span class="ny-y">2027</span><p class="ny-p"></p>' +
    '<button type="button" class="ny-b"></button></div>';
  box.querySelector(".ny-x").setAttribute("aria-label", s.c); box.querySelector(".ny-x").textContent = "\u00d7";
  box.querySelector(".ny-k").textContent = "\u2726 " + NAME + " \u2726";
  box.querySelector(".ny-t").textContent = s.t;
  box.querySelector(".ny-p").textContent = s.p;
  box.querySelector(".ny-b").textContent = s.b;
  document.body.appendChild(box);
  requestAnimationFrame(function () { box.classList.add("on"); });

  var done = false, raf = 0, timer;
  function close() {
    if (done) return; done = true; clearTimeout(timer);
    box.classList.remove("on");
    setTimeout(function () { cancelAnimationFrame(raf); box.remove(); css.remove(); }, 550);
    document.removeEventListener("keydown", onKey);
  }
  function onKey(e) { if (e.key === "Escape") close(); }
  box.querySelector(".ny-x").onclick = close; box.querySelector(".ny-b").onclick = close;
  box.addEventListener("click", function (e) { if (e.target === box) close(); });
  document.addEventListener("keydown", onKey);
  timer = setTimeout(close, 8000);                      // inajifunga yenyewe; ukurasa haufungiwi muda mrefu
  try { box.querySelector(".ny-b").focus({ preventScroll: true }); } catch (e) {}

  if (still) return;                                    // reduced motion: ujumbe bila fataki

  var cv = box.querySelector("canvas"), cx = cv.getContext("2d"), W, H, dpr = Math.min(window.devicePixelRatio || 1, 2);
  function size() { W = innerWidth; H = innerHeight; cv.width = W * dpr; cv.height = H * dpr; cx.setTransform(dpr, 0, 0, dpr, 0, 0); }
  size(); addEventListener("resize", size);
  var COLORS = [GOLD, "#ffd36e", "#ffffff", "#4fa3ff", "#22B8E0", "#ff6b6b", "#3ddc97"];
  var small = W < 600, MAX = small ? 380 : 900;
  var rockets = [], sparks = [], last = 0, next = 0;
  function launch() {
    rockets.push({ x: W * (0.12 + Math.random() * 0.76), y: H, vx: (Math.random() - 0.5) * 1.2, vy: -(H * 0.011 + Math.random() * H * 0.004 + 6),
                   ty: H * (0.12 + Math.random() * 0.32), c: COLORS[(Math.random() * COLORS.length) | 0] });
  }
  function burst(r) {
    var n = small ? 46 : 74, c2 = COLORS[(Math.random() * COLORS.length) | 0];
    for (var i = 0; i < n && sparks.length < MAX; i++) {
      var a = (i / n) * Math.PI * 2, sp = 1.6 + Math.random() * (small ? 3.2 : 4.4);
      sparks.push({ x: r.x, y: r.y, vx: Math.cos(a) * sp, vy: Math.sin(a) * sp, life: 1, d: 0.011 + Math.random() * 0.012, c: i % 3 ? r.c : c2 });
    }
  }
  function frame(t) {
    raf = requestAnimationFrame(frame);
    var dt = Math.min((t - (last || t)) / 16.7, 3); last = t;
    if (t > next) { launch(); if (Math.random() < 0.45) launch(); next = t + 380 + Math.random() * 420; }
    cx.globalCompositeOperation = "destination-out"; cx.fillStyle = "rgba(0,0,0,.22)"; cx.fillRect(0, 0, W, H);
    cx.globalCompositeOperation = "lighter";
    for (var i = rockets.length - 1; i >= 0; i--) {
      var r = rockets[i]; r.x += r.vx * dt; r.y += r.vy * dt; r.vy += 0.12 * dt;
      cx.fillStyle = r.c; cx.beginPath(); cx.arc(r.x, r.y, 2.2, 0, 6.283); cx.fill();
      if (r.y <= r.ty || r.vy >= 0) { burst(r); rockets.splice(i, 1); }
    }
    for (var j = sparks.length - 1; j >= 0; j--) {
      var p = sparks[j]; p.x += p.vx * dt; p.y += p.vy * dt; p.vx *= 0.985; p.vy = p.vy * 0.985 + 0.05 * dt; p.life -= p.d * dt;
      if (p.life <= 0) { sparks.splice(j, 1); continue; }
      cx.globalAlpha = p.life; cx.fillStyle = p.c; cx.beginPath(); cx.arc(p.x, p.y, 2, 0, 6.283); cx.fill();
    }
    cx.globalAlpha = 1;
  }
  launch(); launch(); raf = requestAnimationFrame(frame);
})();
