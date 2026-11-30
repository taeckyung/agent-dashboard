// Browser side of the web workplace. Without it every page still works as plain links and forms.
// With it: links and forms swap the page in place, a session updates part by part as the agents work,
// and files can be dropped or pasted into the input box.
(() => {
  const $ = (selector, root = document) => root.querySelector(selector);
  // Words of this file in the page's language, by id: the server puts them on <html data-t> (i18n.JS).
  const tr = (id) => (JSON.parse(document.documentElement.dataset.t || "{}"))[id] || id;
  const btwStarts = new Map();  // /btw question (data-id) -> the earliest start this tab worked out: a live answer that waited up to 25 s carries an older data-age
  const MINE = document.currentScript?.dataset.v || "";  // the app.js this tab runs; after a restart the server may have another
  const wide = () => matchMedia("(min-width:901px)").matches;
  let watch = null; // AbortController of whatever keeps the current page up to date
  let shelved = null; // {path, top} of the talk when a panel last covered it: on a phone the panel hides it and its scroll reads 0

  // The height the phone's keyboard leaves: a talk shrinks to it, so the input box stays in view (styles.py, --app-h).
  const vv = window.visualViewport;
  const fitHeight = () => {
    if (vv && Math.abs(vv.scale - 1) > 0.01) return;  // a pinch zoom also shrinks the visual viewport: keep the height
    document.documentElement.style.setProperty("--app-h", Math.round(vv ? vv.height : innerHeight) + "px");
  };
  (vv || window).addEventListener("resize", fitHeight);
  fitHeight();

  // The phone's sidebar is a drawer: the menu button opens it, a tap beside it or Escape shuts it, a page swap (a choice in it) leaves it shut.
  const drawer = open => document.body.classList.toggle("drawer", open);
  const home = () => !wide() && document.body.classList.contains("page-home");  // the home address: the list, out over the inbox
  document.addEventListener("click", e => {
    if (e.target.closest(".menu-btn")) return drawer(true);
    if (!wide() && document.body.classList.contains("drawer") && !e.target.closest(".side")) { e.preventDefault(); e.stopPropagation(); drawer(false); }
  }, true);
  document.addEventListener("keydown", e => { if (e.key === "Escape") drawer(false); });

  // A short message at the bottom of the screen: why something was refused. It stays long enough to be read.
  function toast(text, ms = 7000) {
    document.getElementById("toast")?.remove();
    const box = document.createElement("div");
    box.id = "toast";
    box.textContent = text;
    document.body.append(box);
    setTimeout(() => box.remove(), ms);
  }

  // Put a fetched page in place of the current one, keeping the scroll of the columns.
  // keepTalk false: the talk goes to its bottom, as after the user's own message.
  function swap(html, url, push, keepTalk = true) {
    const doc = new DOMParser().parseFromString(html, "text/html");
    const app = doc.querySelector(".app");
    if (!app) return false;
    keepDrafts();
    const theirs = doc.querySelector("script[data-v]")?.dataset.v;
    if (theirs && MINE && theirs !== MINE) { location.href = url; return true; }  // the page needs the app.js the server has now: load it whole
    const side = $(".side")?.scrollTop || 0;
    const same = new URL(url, location.href).pathname === location.pathname;  // the same session: a panel opened, a question closed
    const box = $("#thread");
    if (box && box.clientHeight) shelved = { path: location.pathname, top: box.scrollTop };
    const seen = box && (box.clientHeight ? box.scrollTop : shelved?.path === location.pathname ? shelved.top : null);
    const talk = same && keepTalk && box ? seen : null;
    const flow = same && $("#flow") ? $("#flow").scrollTop : null;
    document.title = doc.title;
    const kept = !push && document.body.classList.contains("drawer");  // the same page looked at again: the drawer stays as it was
    document.body.className = doc.body.className;
    drawer(kept || (push && home()));
    const pane = $(".pane"), fresh = $(".pane", app), file = el => el?.querySelector("a[download]")?.getAttribute("href");
    if (same && file(pane) && file(pane) === file(fresh)) {  // the same file stays in the panel: its node is kept, so a frame is not loaded again and keeps its zoom and page
      const old = $(".app");
      old.className = app.className;
      [...old.children].forEach(child => child !== pane && child.remove());
      [...app.children].forEach(child => child !== fresh && pane.before(child));
    } else $(".app").replaceWith(app);
    if ($(".side")) $(".side").scrollTop = side;
    if (push) history.pushState({}, "", url);
    init(talk);
    if (flow !== null && $("#flow")) $("#flow").scrollTop = flow;
    return true;
  }

  async function go(url, push = true) {
    try {
      const res = await fetch(url);
      if (!swap(await res.text(), res.url + new URL(url, location.href).hash, push)) location.href = url;  // fetch drops the #part: keep it, init reads it
    } catch { location.href = url; }
  }

  document.addEventListener("click", e => {
    const a = e.target.closest("a");
    if (!a || a.getAttribute("target") || e.defaultPrevented || e.button || e.metaKey || e.ctrlKey || e.shiftKey) return;
    const url = new URL(a.getAttribute("href") || "", location.href);  // by attribute: a link inside the flow picture is an SVG element
    if (url.origin !== location.origin || url.pathname.includes("/file/")) return;
    e.preventDefault();
    go(url.href);
  });

  document.addEventListener("submit", async e => {
    const form = e.target;
    e.preventDefault();
    if (form.matches(".search")) return go("/?q=" + encodeURIComponent(form.q.value));
    if (form.dataset.busy) return;  // Enter pressed again while the first one is on its way
    form.dataset.busy = "1";
    const data = new FormData(form, e.submitter);
    if (form.picked) {
      data.delete("files");
      form.picked.forEach(file => data.append("files", file, file.name));
    }
    const button = e.submitter || $("button", form);
    if (button) button.disabled = true;
    try {
      const res = await fetch(e.submitter?.hasAttribute("formaction") ? e.submitter.formAction : form.action, { method: "POST", body: data });  // ■ goes to /stop by its formaction
      const html = await res.text();
      const said = (e.submitter?.getAttribute("formaction") || form.getAttribute("action") || "").endsWith("/say");  // the user's own message: show it, wherever the talk was
      if (res.ok && form.matches(".composer") && !e.submitter?.hasAttribute("formaction")) {  // sent: the kept words go
        localStorage.removeItem(draftKey(form));
        $("textarea", form).value = "";
      }
      const sideQuestion = /^\s*\/btw(\s|$)/.test(data.get("text") || "");  // a side question takes the panel: its answer shows there
      const keep = said && !sideQuestion && res.ok && new URL(res.url).pathname === location.pathname && new URLSearchParams(location.search).has("f");  // a file in the panel stays open: only its × closes it
      const page = keep ? await (await fetch(location.href)).text() : html;
      if (!res.ok || !swap(page, keep ? location.href : res.url, !keep, !said)) toast(res.ok ? tr("swap_failed") : html.slice(0, 200));
    } catch { toast(tr("unreachable")); }
    delete form.dataset.busy;
    if (button) button.disabled = false;
  });

  window.addEventListener("popstate", () => go(location.href, false));

  // One part of a session changed: replace that part only. A part sent without its HTML is one we already hold.
  function apply(box, data) {
    if (data.js && MINE && data.js !== MINE) { keepDrafts(); location.reload(); return; }  // the server was restarted with another app.js: this tab's one would miss what it sends
    const bottom = box.scrollHeight - box.scrollTop - box.clientHeight < 60;
    const have = new Map([...box.children].map(node => [node.dataset.k, node]));
    let before = null;
    for (const [key, hash, html] of data.items) {
      let node = have.get(key);
      if (html !== null && (!node || node.dataset.h !== hash) && !node?.querySelector(".msg.editing")) {  // a message being edited is not replaced under the user's hands
        const open = node ? [...node.querySelectorAll("details")].map(d => d.open) : [];
        const fresh = document.createElement("div");
        fresh.dataset.k = key;
        fresh.dataset.h = hash;
        fresh.innerHTML = html;
        fresh.querySelectorAll("details").forEach((d, i) => { if (open[i]) d.open = true; });
        if (node) node.replaceWith(fresh); else if (before) before.after(fresh); else box.prepend(fresh);
        node = fresh;
      }
      have.delete(key);
      if (node) before = node;
    }
    have.forEach(node => node.remove());
    for (const id of ["dock", "working"]) {
      const node = document.getElementById(id);
      if (node && node.innerHTML !== data[id]) node.innerHTML = data[id];
    }
    const btw = document.getElementById("btwbody");  // the /btw panel: the answer fills it in place
    if (typeof data.btw === "string" && !btw !== !data.btw && !$(".pane:not(.btw)")) { go(location.href, false); return; }  // opened or shut elsewhere: draw the page again
    if (btw && typeof data.btw === "string" && btw.innerHTML !== data.btw) { btw.innerHTML = data.btw; btw.scrollTop = btw.scrollHeight; countBtw(); }
    if (bottom) box.scrollTop = box.scrollHeight;
    if (data.title) document.title = data.title;
    const heading = $(".head h1");
    if (heading && data.heading && heading.textContent !== data.heading) heading.textContent = data.heading;  // the session's title, renamed or named by the model
    const pill = $("#pill");
    if (pill) { pill.textContent = data.status; pill.className = "pill" + (data.need ? " need" : ""); }
    const side = $(".side");
    const fresh = data.side && new DOMParser().parseFromString(data.side, "text/html").querySelector(".side");
    if (side && fresh && !side.contains(document.activeElement) && !$("details.add[open], details.settings[open]") && asServed(side).outerHTML !== fresh.outerHTML) {
      const scroll = side.scrollTop;
      side.replaceWith(fresh);
      fresh.scrollTop = scroll;
      showFolds();
      showPush();
      showTheme();
      showBadge();
    }
  }

  // Ask the server for the session; it answers as soon as something differs from the version we hold.
  async function live(box, signal) {
    const path = location.pathname;
    let version = "";
    while (!signal.aborted) {
      try {
        const held = [...box.children].map(node => node.dataset.h).join(",");
        const res = await fetch(`${path}/live?v=${version}&m=${box.dataset.open}&h=${held}&seen=${document.hidden ? 0 : 1}`, { signal });  // a hidden page has seen nothing
        if (!res.ok) throw new Error(res.status);
        const data = await res.json();
        if (signal.aborted) return;
        if (data.v !== version) apply(box, data);
        version = data.v;
      } catch {
        if (signal.aborted) return;
        await new Promise(done => setTimeout(done, 1000));
      }
    }
  }

  // Something in an input box a swap would lose: files picked. Words are kept as drafts and come back in the new box.
  const unsent = () => [...document.querySelectorAll("form.composer")].some(form => form.picked?.length);

  // The inbox and the lists have no live channel: look again now and then, unless the user is typing.
  async function refresh(signal) {
    while (!signal.aborted) {
      await new Promise(done => setTimeout(done, 2000));
      if (signal.aborted || document.hidden || document.activeElement?.matches("input, textarea, select")) continue;
      if ($(".app input[type=radio]:checked")) continue;  // an answer picked and not sent yet: the page from the server has none
      if (hearing || unsent()) continue;  // dictation running or files picked: a swap would stop or lose them
      try {
        const html = await (await fetch(location.href, { signal })).text();
        const main = new DOMParser().parseFromString(html, "text/html").querySelector(".app");
        if (!signal.aborted && !hearing && !unsent() && main && main.innerHTML !== asServed($(".app")).innerHTML && !$("details.add[open], details.settings[open]")) {  // looked at again: the mic may have been pressed meanwhile
          const open = !!$("details.older[open]");
          swap(html, location.href, false);
          if (open && $("details.older")) $("details.older").open = true;
        }
      } catch { /* try again on the next round */ }
    }
  }

  // After "/" at the start of the box: commands and skills. After "@": the agents. Arrow keys and Enter, or the mouse.
  let offered = null;
  const offers = async () => offered || (offered = await (await fetch("/commands")).json());
  function menu(form) {
    const area = $("textarea", form), box = $(".menu", form);
    let rows = [], at = 0, token = null;
    const close = () => { box.hidden = true; rows = []; };
    const pick = i => {
      const text = rows[i].insert, end = token.start + text.length;
      area.value = area.value.slice(0, token.start) + text + area.value.slice(token.end);
      area.setSelectionRange(end, end);
      close();
      area.focus();
    };
    const draw = () => {
      box.replaceChildren(...rows.map((row, i) => {
        const line = document.createElement("div"), name = document.createElement("b"), desc = document.createElement("span"), kind = document.createElement("i");
        if (i === at) line.className = "on";
        name.textContent = row.label;
        desc.textContent = row.desc || "";
        kind.textContent = row.kind || "";
        line.append(name, desc, kind);
        line.onmousedown = e => { e.preventDefault(); pick(i); };
        return line;
      }));
      box.hidden = !rows.length;
      $(".on", box)?.scrollIntoView({ block: "nearest" });
    };
    const look = async () => {
      const upto = area.value.slice(0, area.selectionStart);
      const slash = /^\/([\w:-]*)$/.exec(upto), who = /(^|\s)@([^\s@]*)$/.exec(upto);
      if (!slash && !who) return close();
      const data = await offers(), typed = (slash ? slash[1] : who[2]).toLowerCase();
      const first = name => (name.toLowerCase().startsWith(typed) ? 0 : 1);
      if (slash) {
        token = { start: 0, end: upto.length };
        rows = data.commands.filter(c => c.name.toLowerCase().includes(typed)).sort((a, b) => first(a.name) - first(b.name)).slice(0, 60)
          .map(c => ({ label: "/" + c.name, desc: c.desc, kind: c.kind, insert: "/" + c.name + " " }));
      } else {
        token = { start: upto.length - who[2].length - 1, end: upto.length };
        rows = data.agents.filter(n => n.toLowerCase().includes(typed)).map(n => ({ label: "@" + n, insert: "@" + n + " " }));
      }
      at = 0;
      draw();
    };
    area.addEventListener("input", look);
    area.addEventListener("blur", () => setTimeout(close, 150));
    area.addEventListener("keydown", e => {  // registered before the handler that sends on Enter
      if (box.hidden || e.isComposing) return;
      if (e.key === "ArrowDown" || e.key === "ArrowUp") at = (at + (e.key === "ArrowDown" ? 1 : rows.length - 1)) % rows.length;
      else if (e.key === "Enter" || e.key === "Tab") pick(at);
      else if (e.key === "Escape") close();
      else return;
      e.preventDefault();
      e.stopImmediatePropagation();
      if (!box.hidden) draw();
    });
  }

  // The microphone: the browser's own speech recognition writes what is said at the cursor. Nothing is sent by itself.
  // Hidden where the browser has no speech recognition. The language is the browser's.
  const Speech = window.SpeechRecognition || window.webkitSpeechRecognition;
  let hearing = null;  // the recognition running now: stopped when the page is swapped
  function put(area, text) {
    const start = area.selectionStart, end = area.selectionEnd, value = area.value;
    const before = start && !/\s/.test(value[start - 1]) ? " " : "", after = end < value.length && !/\s/.test(value[end]) ? " " : "";
    area.setRangeText(before + text + after, start, end, "end");
    area.dispatchEvent(new Event("input"));  // the box grows to fit
  }
  function dictate(form, area) {
    const button = $(".mic", form);
    if (!button || !Speech) return;
    button.hidden = false;
    let rec = null;
    const note = text => {
      const span = document.createElement("span");
      span.className = "hint micnote";
      span.textContent = text;
      button.after(span);
    };
    button.addEventListener("click", () => {
      if (rec) return rec.stop();
      $(".micnote", form)?.remove();
      rec = hearing = new Speech();
      rec.lang = navigator.language;
      rec.continuous = true;
      rec.onresult = e => {
        for (let i = e.resultIndex; i < e.results.length; i++) if (e.results[i].isFinal) put(area, e.results[i][0].transcript.trim());
      };
      rec.onerror = e => {
        if (e.error === "not-allowed" || e.error === "service-not-allowed") note(tr("mic_denied"));
        else if (e.error !== "no-speech" && e.error !== "aborted") note(`${tr("voice_failed")} ${e.error}`);
      };
      rec.onend = () => { if (hearing === rec) hearing = null; rec = null; button.classList.remove("on"); };
      button.classList.add("on");
      try { rec.start(); } catch (err) {  // no onend follows: undone here, or the page would stay held still
        hearing = rec = null;
        button.classList.remove("on");
        note(`${tr("voice_failed")} ${err.name}`);
      }
    });
  }

  // The input box: files picked, dropped or pasted are listed and can be taken out before sending.
  // What is typed in an input box is kept per box (a session's, a topic's new-session box) until it is sent:
  // opening another page, the way back, a reload or a server restart bring it back.
  const draftKey = form => "draft:" + form.getAttribute("action") + "|" + ($("input[name=channel]", form)?.value || "") + "|" + ($("input[name=answers]", form)?.value || "");  // answering one question: its own draft
  function keepDraft(form) {
    const text = $("textarea", form)?.value || "";
    if (text.trim()) localStorage.setItem(draftKey(form), text); else localStorage.removeItem(draftKey(form));
  }
  const keepDrafts = () => document.querySelectorAll("form.composer").forEach(keepDraft);
  addEventListener("pagehide", keepDrafts);

  function composer(form) {
    const input = $("input[type=file]", form), chips = $(".atts", form), area = $("textarea", form), zone = form.closest(".main");
    const fit = () => { area.style.height = "auto"; area.style.height = area.scrollHeight + "px"; };
    if (area && !area.value) area.value = localStorage.getItem(draftKey(form)) || "";
    if (area?.value && area.offsetParent) fit();  // words brought back: as tall as when they were typed (a hidden box has no height to take)
    area?.addEventListener("input", () => keepDraft(form));
    const picked = form.picked = [];
    menu(form);
    dictate(form, area);
    const draw = () => {
      chips.replaceChildren(...picked.map((file, i) => {
        const chip = document.createElement("span"), name = document.createElement("span"), drop = document.createElement("button");
        chip.className = "file";
        name.textContent = `${file.name} · ${Math.max(1, Math.round(file.size / 1024))}KB`;
        drop.type = "button";
        drop.textContent = "×";
        drop.title = tr("remove");
        drop.onclick = () => { picked.splice(i, 1); draw(); };
        chip.append(name, drop);
        return chip;
      }));
    };
    const add = files => { picked.push(...files); draw(); };
    input.addEventListener("change", () => { add(input.files); input.value = ""; });
    form.addEventListener("paste", e => {
      if (e.clipboardData.files.length) { e.preventDefault(); add(e.clipboardData.files); }
    });
    zone.addEventListener("dragover", e => {
      if ([...e.dataTransfer.types].includes("Files")) { e.preventDefault(); zone.classList.add("drop"); }
    });
    zone.addEventListener("dragleave", e => { if (!zone.contains(e.relatedTarget)) zone.classList.remove("drop"); });
    zone.addEventListener("drop", e => {
      if (!e.dataTransfer.files.length) return;
      e.preventDefault();
      zone.classList.remove("drop");
      add(e.dataTransfer.files);
      area.focus();
    });
    area.addEventListener("input", fit);
    area.addEventListener("keydown", e => {  // Enter sends, Shift+Enter breaks the line; not while a Korean syllable is being composed
      if (e.key !== "Enter" || e.isComposing || e.shiftKey) return;
      const cut = $(".cut", form);  // shown while agents work: Ctrl+Enter sends behind them; Enter stops them and sends this as the new order
      if ((e.ctrlKey || e.metaKey) && cut && cut.offsetParent) { e.preventDefault(); form.requestSubmit(cut); }
      else if (wide() || e.ctrlKey || e.metaKey) { e.preventDefault(); form.requestSubmit($(".send", form)); }
    });
  }

  // In the sidebar a topic is dragged to a new place among the topics, and a session onto the topic it should move to.
  let dragged = null, moving = null;  // name of the topic in hand; address of the session in hand
  const row = e => e.target.closest?.(".side .topic");
  const clear = () => document.querySelectorAll(".side .topic, .side .sub").forEach(t => t.classList.remove("over-top", "over-bottom", "dragging", "into"));
  document.addEventListener("dragstart", e => {
    const session = e.target.closest?.(".side .sub[data-session]"), topic = row(e);
    if (!session && !topic) return;
    if (session) moving = new URL(session.getAttribute("href"), location.href).pathname; else dragged = topic.dataset.topic;
    e.dataTransfer.effectAllowed = "move";
    e.dataTransfer.setData("text/plain", session ? session.dataset.session : dragged);
    (session || topic).classList.add("dragging");
  });
  document.addEventListener("dragover", e => {
    const over = row(e);
    if (!over || !(dragged || moving)) return;
    e.preventDefault();
    document.querySelectorAll(".side .topic").forEach(t => t.classList.remove("over-top", "over-bottom", "into"));
    if (moving) return over.classList.add("into");
    const top = e.clientY < over.getBoundingClientRect().top + over.offsetHeight / 2;
    if (over.dataset.topic !== dragged) over.classList.add(top ? "over-top" : "over-bottom");
  });
  document.addEventListener("dragend", () => { dragged = moving = null; clear(); });
  document.addEventListener("drop", async e => {
    const over = row(e);
    if (!over || !(dragged || moving)) return;
    e.preventDefault();
    const data = new FormData();
    if (moving) {
      data.append("topic", over.dataset.topic);
      const here = location.pathname === moving, res = await fetch(moving + "/move", { method: "POST", body: data });
      const text = await res.text();
      if (!res.ok) toast(text.slice(0, 200)); else if (here) swap(text, res.url, true); else go(location.href, false);
    } else if (over.dataset.topic !== dragged) {
      const names = [...document.querySelectorAll(".side .topic")].map(t => t.dataset.topic).filter(name => name !== dragged);
      names.splice(names.indexOf(over.dataset.topic) + (over.classList.contains("over-bottom") ? 1 : 0), 0, dragged);
      names.forEach(name => data.append("topic", name));
      await fetch("/order", { method: "POST", body: data });
      go(location.href, false);
    }
    dragged = moving = null;
    clear();
  });

  // The edge between the talk and the panel is dragged to set the panel's width. The width is kept in this browser.
  const SIDE = 264, TALK_MIN = 360, PANE_MIN = 320, KEPT = "pane-width";
  const fit = width => Math.max(PANE_MIN, Math.min(width, innerWidth - SIDE - TALK_MIN));
  const setPane = width => document.documentElement.style.setProperty("--pane", fit(width) + "px");
  if (+localStorage.getItem(KEPT)) setPane(+localStorage.getItem(KEPT));
  addEventListener("resize", () => { if (+localStorage.getItem(KEPT)) setPane(+localStorage.getItem(KEPT)); });
  document.addEventListener("pointerdown", e => {
    const grip = e.target.closest?.(".grip");
    if (!grip || e.button) return;
    e.preventDefault();
    grip.setPointerCapture(e.pointerId);  // the moves keep coming here, also while the pointer is over a frame in the panel
    document.body.classList.add("resizing");
    const move = at => setPane(innerWidth - at.clientX);
    const done = () => {
      grip.removeEventListener("pointermove", move);
      document.body.classList.remove("resizing");
      localStorage.setItem(KEPT, parseInt(getComputedStyle(document.documentElement).getPropertyValue("--pane")) || "");
    };
    grip.addEventListener("pointermove", move);
    grip.addEventListener("pointerup", done, { once: true });
    grip.addEventListener("pointercancel", done, { once: true });
  });
  document.addEventListener("dblclick", e => {
    if (!e.target.closest?.(".grip")) return;
    localStorage.removeItem(KEPT);
    document.documentElement.style.removeProperty("--pane");
  });

  // Notifications: the button in the sidebar subscribes this browser to the pushes of the server, or cancels that.
  // It stays hidden where the browser cannot do it, or the server has no keys.
  const bytes = text => Uint8Array.from(atob(text.replace(/-/g, "+").replace(/_/g, "/")), c => c.charCodeAt(0));
  const send = (path, fields) => fetch(path, { method: "POST", body: new URLSearchParams(fields) });
  // The server always sends the button hidden; its state lives here and is put back after the sidebar is replaced.
  let pushKey = "", pushLabel = "", pushOn = false;  // pushLabel "" while this browser cannot use push: the button stays hidden
  let servedLabel = null;  // the text the server gives the button, read before the button is first changed
  function showPush() {
    const button = $("#push");
    if (!button || !pushLabel) return;
    if (button.hidden) servedLabel = button.textContent;  // a button still as the server sent it
    button.textContent = pushLabel;
    button.hidden = false;
  }
  // A copy of node with the button as the server sent it: what is compared with a fresh page, so the button alone never counts as a change.
  function asServed(node) {
    const copy = node.cloneNode(true);
    const button = copy.querySelector("#push");
    if (button && servedLabel !== null) { button.hidden = true; button.textContent = servedLabel; }
    copy.querySelectorAll(".mic").forEach(mic => { mic.hidden = true; mic.classList.remove("on"); });  // shown and lit here, never by the server
    copy.querySelectorAll(".micnote").forEach(note => note.remove());
    copy.querySelectorAll(".tg").forEach(group => setFold(group, group.dataset.shut === "1"));  // folded here, never by the server
    return copy;
  }
  async function pushButton() {
    if (!$("#push") || !("serviceWorker" in navigator) || !("PushManager" in window)) return;
    const found = await fetch("/push/key");
    const { key } = found.ok ? await found.json() : {};
    if (!key) return;  // the public address has no push
    const reg = await navigator.serviceWorker.register("/sw.js");
    pushKey = key;
    pushOn = !!(await reg.pushManager.getSubscription());
    pushLabel = pushOn ? tr("push_off") : tr("push_on");
    showPush();
  }
  // Why the browser said no, told apart by the permission before and after asking. The bracket is for whoever diagnoses it.
  const brand = () => (navigator.userAgentData?.brands || []).map(b => b.brand).find(b => !/Not|Chromium/.test(b)) || (/SamsungBrowser/.test(navigator.userAgent) ? "Samsung Internet" : "?");
  function refusal(before, after) {
    const why = before === "denied" ? tr("push_blocked")
      : after === "default" ? tr("push_no_prompt")
      : tr("push_refused_now");
    return `${why} [${before}→${after}, ${brand()}]`;
  }
  document.addEventListener("click", async e => {
    const button = e.target.closest("#push");
    if (!button) return;
    try {
      const before = Notification.permission;
      // Asked first, while the tap still counts as the user's: a browser may refuse a request that comes after other waits.
      const answer = pushOn || before !== "default" ? before : await Notification.requestPermission();
      const reg = await navigator.serviceWorker.ready;
      const have = await reg.pushManager.getSubscription();
      if (have) {
        await send("/push/unsubscribe", { endpoint: have.endpoint });
        await have.unsubscribe();
      } else {
        if (answer === "denied") return toast(refusal(before, answer), 15000);
        let made;
        try {  // subscribing asks for the permission too, where requestPermission showed nothing
          made = await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: bytes(pushKey) });
        } catch (err) {
          return toast(answer === "granted" ? `${tr("push_register_failed")} ${err.name} [${brand()}]` : refusal(before, Notification.permission), 15000);
        }
        if (!(await send("/push/subscribe", { sub: JSON.stringify(made) })).ok) {
          await made.unsubscribe();  // not kept by the server: the button must not say it is on
          return toast(tr("push_register_refused"));
        }
      }
      pushButton();
    } catch (err) { toast(`${tr("push_setup_failed")} ${err.name} [${brand()}]`, 15000); }
    finally { button.blur(); }  // a focused sidebar is never replaced: the live updates would stop
  });

  // The colour theme: chosen in the sidebar's settings, kept in this browser, put on the root element so it outlives page swaps.
  const THEME = "theme";
  const setTheme = name => { if (name && name !== "light") document.documentElement.dataset.theme = name; else delete document.documentElement.dataset.theme; };
  setTheme(localStorage.getItem(THEME));
  function showTheme() {
    const select = $("#theme");
    if (select) select.value = localStorage.getItem(THEME) || "light";
  }
  // The settings close on a click outside them or on Escape: while open they hold the sidebar and the lists still.
  const closeSettings = () => { const open = $("details.settings[open]"); if (open) open.open = false; };
  document.addEventListener("click", e => { if (!e.target.closest?.("details.settings")) closeSettings(); });
  document.addEventListener("keydown", e => { if (e.key === "Escape") closeSettings(); });
  document.addEventListener("change", e => {
    if (e.target.id !== "theme") return;
    localStorage.setItem(THEME, e.target.value);
    setTheme(e.target.value);
  });

  // Each topic in the sidebar folds its sessions. The server opens the topic being looked at; what the user folded
  // is kept in this browser (topic -> shut) and put back after every swap, look again, live update and reload.
  const FOLDS = "folds";
  const folded = () => { try { return JSON.parse(localStorage.getItem(FOLDS)) || {}; } catch { return {}; } };
  function setFold(group, shut) {
    group.classList.toggle("shut", shut);
    group.querySelector(".fold")?.setAttribute("aria-expanded", String(!shut));
  }
  function showFolds() {
    const kept = folded();
    document.querySelectorAll(".side .tg").forEach(group => { if (group.dataset.topic in kept) setFold(group, kept[group.dataset.topic]); });
  }
  document.addEventListener("click", e => {
    const button = e.target.closest?.(".side .fold");
    if (!button) return;
    const group = button.closest(".tg"), shut = !group.classList.contains("shut");
    setFold(group, shut);
    localStorage.setItem(FOLDS, JSON.stringify({ ...folded(), [group.dataset.topic]: shut }));
    button.blur();  // a focused sidebar is never replaced: the live updates would stop
  });

  // The copy icon of a code block. Over plain http (a Tailscale address) the Clipboard API is missing: a hidden field is copied instead.
  async function copyText(text) {
    if (navigator.clipboard && window.isSecureContext) return navigator.clipboard.writeText(text);
    const field = document.createElement("textarea");
    field.value = text;
    field.style.cssText = "position:fixed;opacity:0";
    document.body.append(field);
    field.select();
    const ok = document.execCommand("copy");
    field.remove();
    if (!ok) throw new Error("copy refused");
  }
  document.addEventListener("click", async e => {
    const button = e.target.closest?.(".codebox .copy");
    if (!button) return;
    try {
      await copyText(button.parentElement.querySelector("pre.code").textContent);
      button.classList.add("done");
      setTimeout(() => button.classList.remove("done"), 1200);
    } catch { toast(tr("copy_failed")); }
  });

  // The edit icon of a message of mine: its form opens in place of the text; cancel closes it with the original back.
  document.addEventListener("click", e => {
    const button = e.target.closest?.(".msg .icon.edit, .editform .icon.cancel");
    if (!button) return;
    const msg = button.closest(".msg"), form = msg.querySelector("form.editform"), open = button.matches(".edit");
    form.reset();
    form.hidden = !open;
    msg.classList.toggle("editing", open);
    if (open) $("textarea", form).focus();
  });

  // The app icon shows the server's state: the number of sessions waiting for the user, a dot when all work is done and a reply is not yet seen, else nothing.
  function showBadge() {
    const state = $(".side")?.dataset.badge || "0";
    if (navigator.setAppBadge) (state === "dot" ? navigator.setAppBadge() : Number(state) ? navigator.setAppBadge(Number(state)) : navigator.clearAppBadge()).catch(() => {});
  }
  // A session in view: its notification on this device goes now, not when the server's close push arrives.
  function closeShown() {
    if (!$("#thread") || !("serviceWorker" in navigator)) return;
    navigator.serviceWorker.getRegistration().then(reg => reg?.getNotifications({ tag: location.pathname })).then(list => list?.forEach(n => n.close())).catch(() => {});
  }
  // Back in view on a session: what it shows is seen now, not when the waiting live request returns.
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden && $("#thread")) { fetch(`${location.pathname}/live?seen=1&back=1`).catch(() => {}); closeShown(); }
  });

  // A /btw answer being made: count the seconds on from what the server last drew (data-age), with no clock of the server needed.
  // An older data-age never moves the start later: the count goes on instead of falling back.
  function countBtw() {
    const waiting = document.querySelectorAll(".wait[data-age]");
    if (!waiting.length) btwStarts.clear();  // nothing is being answered: what was kept is of no use any more
    waiting.forEach(el => {
      const key = el.dataset.id || "";  // the server's mark of that question: the same words asked again are another question
      const start = Math.min(btwStarts.get(key) ?? Infinity, Date.now() - el.dataset.age * 1000);
      btwStarts.set(key, start);
      el.textContent = tr("btw_waiting").replace("{n}", Math.floor((Date.now() - start) / 1000));
    });
  }
  setInterval(countBtw, 1000);

  // talk: where the messages were scrolled to, when the page that was swapped in is the same session.
  function init(talk = null) {
    if (watch) watch.abort();
    watch = new AbortController();
    hearing?.abort();
    hearing = null;
    const box = $("#thread");
    if (box) { box.scrollTop = talk === null ? box.scrollHeight : talk; live(box, watch.signal); } else refresh(watch.signal);
    document.querySelectorAll("form.composer").forEach(composer);
    showFolds();
    showPush();
    showTheme();
    showBadge();
    closeShown();
    pushButton().catch(() => {});
    if (location.hash === "#say") $("form.composer textarea")?.focus({ preventScroll: true });
  }

  drawer(home());
  init();
})();
