function validateSecureEndpoint(rawUrl) {
  let parsed;
  try {
    parsed = new URL(String(rawUrl || "").trim());
  } catch (_) {
    return { ok: false, reason: "Invalid URL format." };
  }
  if (parsed.protocol === "https:") {
    return { ok: true, url: parsed.origin };
  }
  if (parsed.protocol !== "http:") {
    return { ok: false, reason: "Blocked unsafe protocol. Only HTTPS or private LAN/Hotspot HTTP is allowed." };
  }
  const host = parsed.hostname.toLowerCase();
  const isPrivateLan =
    host === "localhost" ||
    host === "127.0.0.1" ||
    host === "10.0.2.2" ||
    host.endsWith(".local") ||
    /^10\.\d{1,3}\.\d{1,3}\.\d{1,3}$/.test(host) ||
    /^192\.168\.\d{1,3}\.\d{1,3}$/.test(host) ||
    /^172\.(1[6-9]|2\d|3[0-1])\.\d{1,3}\.\d{1,3}$/.test(host);

  if (!isPrivateLan) {
    return {
      ok: false,
      reason: "Blocked unencrypted public HTTP endpoint. Use HTTPS proxy or private Wi-Fi/Hotspot IP.",
    };
  }
  return { ok: true, url: parsed.origin };
}

if (typeof window !== "undefined") {
  (function () {
    const $ = (s) => document.querySelector(s);
    const $$ = (s) => Array.from(document.querySelectorAll(s));

    const defaultOrigin =
      window.location.hostname &&
      window.location.hostname !== "localhost" &&
      window.location.hostname !== "127.0.0.1"
        ? window.location.origin
        : "http://10.136.133.69:8000";

    const state = {
      serverUrl: localStorage.getItem("sara_server_url") || defaultOrigin,
      phoneToken: localStorage.getItem("sara_phone_token") || "",
      proxyAuth: localStorage.getItem("sara_proxy_auth") || "",
      kind: "todo",
      ws: null,
    };

    // Hide motion splash smoothly after intro
    setTimeout(() => {
      const sp = $("#splash");
      if (sp) sp.classList.add("hide");
    }, 1500);

    function toast(msg) {
      const el = $("#toast");
      if (!el) return;
      el.textContent = msg;
      el.style.display = "block";
      clearTimeout(el._t);
      el._t = setTimeout(() => { el.style.display = "none"; }, 2800);
    }

    let wasConnected = false;
    function setLive(ok, label) {
      $("#liveDot")?.classList.toggle("live", ok);
      if ($("#liveText")) $("#liveText").textContent = label || (ok ? "LIVE" : "OFFLINE");
      if ($("#brandTitle")) {
        $("#brandTitle").textContent = ok ? "SARA AGENT ON PHONE" : "SARA AGENT";
      }
      if (ok && !wasConnected) {
        toast("Connected to PC! SARA AGENT ON PHONE is Live.");
      }
      wasConnected = ok;
    }

    function headers() {
      const h = {
        "Content-Type": "application/json",
        "X-Sara-Phone-Token": state.phoneToken,
      };
      if (state.proxyAuth) h["X-Proxy-Auth"] = state.proxyAuth;
      return h;
    }

    function baseUrl() {
      return state.serverUrl.replace(/\/+$/, "");
    }

    function escapeHtml(s) {
      return String(s || "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
    }

    async function syncSnapshot() {
      const check = validateSecureEndpoint(baseUrl());
      if (!check.ok) {
        setLive(false, "BLOCKED");
        return;
      }
      if (!state.phoneToken) {
        setLive(false, "PAIR NEEDED");
        if ($("#hostLabel")) $("#hostLabel").textContent = baseUrl().replace(/^https?:\/\//, "");
        return;
      }
      try {
        const res = await fetch(`${baseUrl()}/api/phone/sync`, { headers: headers() });
        if (res.status === 401) {
          setLive(false, "BAD TOKEN");
          if ($("#diagText")) $("#diagText").textContent = "Invalid X-Sara-Phone-Token. Copy it from PC Settings -> Phone Sync.";
          return;
        }
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        const data = await res.json();
        renderTodos(data.boss_todos || [], data.tasks || []);
        renderReminders(data.reminders || []);
        renderGuild(data.guild_messages || []);
        if ($("#hostLabel")) $("#hostLabel").textContent = baseUrl().replace(/^https?:\/\//, "");
        if (!state.ws || state.ws.readyState !== 1) setLive(true, "SYNCED");
      } catch (_) {
        setLive(false, "OFFLINE");
      }
    }

    function connectWebSocket() {
      if (!state.phoneToken) return;
      const check = validateSecureEndpoint(baseUrl());
      if (!check.ok) return;
      try {
        if (state.ws) state.ws.close();
        const wsBase = baseUrl().replace(/^http:/i, "ws:").replace(/^https:/i, "wss:");
        const ws = new WebSocket(`${wsBase}/api/phone/ws/live?token=${encodeURIComponent(state.phoneToken)}&client=phone`);
        state.ws = ws;
        ws.onopen = () => setLive(true, "LIVE WS");
        ws.onmessage = (ev) => {
          try {
            const msg = JSON.parse(ev.data || "{}");
            if (msg.event === "guild.message" && msg.data?.sender === "pc") {
              toast(`⚔ Guild (PC): ${msg.data.body}`);
            }
          } catch (_) {}
          syncSnapshot();
        };
        ws.onclose = () => {
          setLive(false, "RECONNECTING");
          setTimeout(connectWebSocket, 4500);
        };
      } catch (_) {
        setLive(false, "OFFLINE");
      }
    }

    function renderTodos(todos, tasks = []) {
      const root = $("#todosList");
      if (!root) return;
      const cards = [];
      for (const t of todos) {
        cards.push(`
          <div class="item">
            <div class="item-top">
              <strong>#${t.id} ${escapeHtml(t.title)}</strong>
              <span class="badge ${t.status}">${t.status}</span>
            </div>
            <div class="brand-host">Priority: ${t.priority} · ${t.category}</div>
            ${t.result_summary ? `<div class="reply-box">${escapeHtml(t.result_summary)}</div>` : ""}
            ${t.status === "queued" ? `<button class="chip" data-run-id="${t.id}">▶ Run on PC</button>` : ""}
          </div>
        `);
      }
      for (const tk of tasks) {
        cards.push(`
          <div class="item">
            <div class="item-top">
              <strong>Task #${tk.id}: ${escapeHtml(tk.title)}</strong>
              <span class="badge ${tk.status}">${tk.status}</span>
            </div>
            <div class="brand-host">Priority: ${tk.priority}</div>
          </div>
        `);
      }
      root.innerHTML = cards.length ? cards.join("") : `<div class="brand-host">No tasks assigned yet.</div>`;
      $$("[data-run-id]").forEach((btn) => {
        btn.addEventListener("click", () => runTodo(Number(btn.dataset.runId)));
      });
    }

    function renderGuild(msgs) {
      const root = $("#guildMessages");
      if (!root) return;
      if (!msgs.length) {
        root.innerHTML = `<div class="brand-host">No Guild messages yet. Text info or randoms here!</div>`;
        return;
      }
      root.innerHTML = msgs.map((m) => {
        const isPhone = m.sender === "phone";
        return `
          <div style="display:flex;justify-content:${isPhone ? "flex-end" : "flex-start"};">
            <div style="max-width:84%;padding:8px 11px;border-radius:12px;font-size:13px;background:${isPhone ? "#0055FF" : "#102038"};border:1px solid rgba(182,196,255,0.18);">
              <div style="font-size:10px;opacity:0.75;font-weight:700;margin-bottom:2px;">${isPhone ? "PHONE" : "PC"}</div>
              <div>${escapeHtml(m.body)}</div>
            </div>
          </div>
        `;
      }).join("");
      root.scrollTop = root.scrollHeight;
    }

    async function sendGuildMessage() {
      const input = $("#guildInput");
      const body = (input?.value || "").trim();
      if (!body) return;
      if (!state.phoneToken) return toast("Pair token in Link tab first");
      const check = validateSecureEndpoint(baseUrl());
      if (!check.ok) return toast(check.reason);
      input.value = "";
      try {
        const res = await fetch(`${baseUrl()}/api/phone/guild`, {
          method: "POST",
          headers: headers(),
          body: JSON.stringify({ sender: "phone", body }),
        });
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        syncSnapshot();
      } catch (err) {
        toast(`Guild error: ${err.message}`);
      }
    }

    function renderReminders(rems) {
      const root = $("#remindersList");
      if (!root) return;
      if (!rems.length) {
        root.innerHTML = `<div class="brand-host">No reminders synced.</div>`;
        return;
      }
      root.innerHTML = rems.map((r) => `
        <div class="item">
          <div class="item-top">
            <strong>${escapeHtml(r.title)}</strong>
            <span class="badge ${r.status}">${r.status}</span>
          </div>
          <div class="brand-host">${escapeHtml(r.remind_at)}</div>
        </div>
      `).join("");
    }

    async function runTodo(id) {
      try {
        const res = await fetch(`${baseUrl()}/api/phone/todos/${id}/run`, { method: "POST", headers: headers() });
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        toast(`Executed #${id} on PC`);
        syncSnapshot();
      } catch (err) {
        toast(`Run failed: ${err.message}`);
      }
    }

    async function runCommand(cmdText) {
      const command = String(cmdText || "").trim();
      if (!command) return toast("Enter a command first");
      if (!state.phoneToken) return toast("Pair token in Link tab first");
      const check = validateSecureEndpoint(baseUrl());
      if (!check.ok) return toast(check.reason);

      const box = $("#cmdReply");
      box.style.display = "block";
      box.textContent = "Running on PC SARA AGENT...";
      try {
        const res = await fetch(`${baseUrl()}/api/phone/command`, {
          method: "POST",
          headers: headers(),
          body: JSON.stringify({ command }),
        });
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        const data = await res.json();
        box.textContent = data.reply || "Done.";
        $("#cmdInput").value = "";
        syncSnapshot();
      } catch (err) {
        box.textContent = `Error: ${err.message}`;
      }
    }

    async function autoFindPc() {
      const candidates = [
        baseUrl(),
        "http://10.136.133.69:8000",
        "http://192.168.137.1:8000",
        "http://192.168.43.1:8000",
        "http://172.20.10.1:8000",
        "http://127.0.0.1:8000",
      ];
      toast("Scanning Wi-Fi & Hotspot...");
      for (const url of [...new Set(candidates)]) {
        try {
          const ctrl = new AbortController();
          const tid = setTimeout(() => ctrl.abort(), 1400);
          const r = await fetch(`${url}/api/health`, { signal: ctrl.signal });
          clearTimeout(tid);
          if (r.ok) {
            $("#serverUrl").value = url;
            state.serverUrl = url;
            localStorage.setItem("sara_server_url", url);
            toast(`Found PC at ${url}`);
            syncSnapshot();
            connectWebSocket();
            return;
          }
        } catch (_) {}
      }
      toast("No PC found on common IPs. Enter PC IPv4 manually.");
    }

    $$("nav button").forEach((btn) => {
      btn.addEventListener("click", () => {
        $$("nav button").forEach((b) => b.classList.remove("active"));
        btn.classList.add("active");
        $$(".pane").forEach((p) => p.classList.remove("active"));
        $(`#pane-${btn.dataset.tab}`)?.classList.add("active");
      });
    });

    $$("[data-kind]").forEach((btn) => {
      btn.addEventListener("click", () => {
        $$("[data-kind]").forEach((b) => b.classList.remove("active"));
        btn.classList.add("active");
        state.kind = btn.dataset.kind;
        $("#todoOptions").style.display = state.kind === "todo" ? "block" : "none";
        $("#reminderOptions").style.display = state.kind === "reminder" ? "block" : "none";
      });
    });

    $$("[data-rtime]").forEach((btn) => {
      btn.addEventListener("click", () => {
        $("#remindWhen").value = btn.dataset.rtime;
      });
    });

    $$("[data-cmd]").forEach((btn) => {
      btn.addEventListener("click", () => runCommand(btn.dataset.cmd));
    });

    $("#cmdRunBtn")?.addEventListener("click", () => runCommand($("#cmdInput").value));
    $("#cmdInput")?.addEventListener("keydown", (e) => {
      if (e.key === "Enter") runCommand($("#cmdInput").value);
    });
    $("#guildSendBtn")?.addEventListener("click", sendGuildMessage);
    $("#guildInput")?.addEventListener("keydown", (e) => {
      if (e.key === "Enter") sendGuildMessage();
    });

    $("#assignBtn")?.addEventListener("click", async () => {
      const title = $("#assignTitle").value.trim();
      if (!title) return toast("Enter a title first");
      if (!state.phoneToken) return toast("Pair token in Link tab first");
      const check = validateSecureEndpoint(baseUrl());
      if (!check.ok) return toast(check.reason);
      try {
        const body = state.kind === "reminder"
          ? { kind: "reminder", title, remind_at: $("#remindWhen").value.trim() }
          : {
              kind: "todo",
              title,
              instruction: title,
              priority: $("#assignPriority").value,
              run_now: $("#assignRunNow").checked,
            };
        const res = await fetch(`${baseUrl()}/api/phone/assign`, {
          method: "POST",
          headers: headers(),
          body: JSON.stringify(body),
        });
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        $("#assignTitle").value = "";
        toast(state.kind === "reminder" ? "Reminder synced to PC!" : "Task assigned & synced!");
        syncSnapshot();
      } catch (err) {
        toast(`Failed: ${err.message}`);
      }
    });

    $("#savePairBtn")?.addEventListener("click", () => {
      const candidate = $("#serverUrl").value.trim() || defaultOrigin;
      const check = validateSecureEndpoint(candidate);
      if (!check.ok) {
        setLive(false, "BLOCKED");
        return toast(check.reason);
      }
      state.serverUrl = candidate;
      state.phoneToken = $("#phoneToken").value.trim();
      state.proxyAuth = $("#proxyAuth").value.trim();
      localStorage.setItem("sara_server_url", state.serverUrl);
      localStorage.setItem("sara_phone_token", state.phoneToken);
      localStorage.setItem("sara_proxy_auth", state.proxyAuth);
      toast("Connecting live...");
      syncSnapshot();
      connectWebSocket();
    });

    $("#autoFindBtn")?.addEventListener("click", autoFindPc);
    $("#refreshBtn")?.addEventListener("click", syncSnapshot);

    if ($("#serverUrl")) $("#serverUrl").value = state.serverUrl;
    if ($("#phoneToken")) $("#phoneToken").value = state.phoneToken;
    if ($("#proxyAuth")) $("#proxyAuth").value = state.proxyAuth;

    syncSnapshot();
    connectWebSocket();
    setInterval(syncSnapshot, 10000);
  })();
}

if (typeof module !== "undefined" && module.exports) {
  module.exports = { validateSecureEndpoint };
}
