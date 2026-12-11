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
    return { ok: false, reason: "Blocked unsafe protocol. Only HTTPS or private LAN HTTP is allowed." };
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
      reason: "Blocked unencrypted public HTTP endpoint. Use HTTPS proxy or private LAN IP.",
    };
  }
  return { ok: true, url: parsed.origin };
}

if (typeof window !== "undefined") {
  (function () {
    const $ = (s) => document.querySelector(s);
    const $$ = (s) => Array.from(document.querySelectorAll(s));

    const state = {
      serverUrl: localStorage.getItem("sara_server_url") || window.location.origin,
      phoneToken: localStorage.getItem("sara_phone_token") || "",
      proxyAuth: localStorage.getItem("sara_proxy_auth") || "",
      kind: "todo",
      ws: null,
    };

    function toast(msg) {
      const el = $("#toast");
      el.textContent = msg;
      el.style.display = "block";
      clearTimeout(el._t);
      el._t = setTimeout(() => { el.style.display = "none"; }, 2600);
    }

    function setLive(ok, label) {
      $("#liveDot").classList.toggle("live", ok);
      $("#liveText").textContent = label || (ok ? "LIVE SYNC" : "OFFLINE");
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

    async function syncSnapshot() {
      if (!state.phoneToken) {
        setLive(false, "PAIR NEEDED");
        return;
      }
      const check = validateSecureEndpoint(baseUrl());
      if (!check.ok) {
        setLive(false, "BLOCKED");
        return toast(check.reason);
      }
      try {
        const res = await fetch(`${baseUrl()}/api/phone/sync`, { headers: headers() });
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        const data = await res.json();
        renderTodos(data.boss_todos || []);
        renderReminders(data.reminders || []);
        $("#hostLabel").textContent = baseUrl().replace(/^https?:\/\//, "");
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
        const ws = new WebSocket(`${wsBase}/api/phone/ws/live?token=${encodeURIComponent(state.phoneToken)}`);
        state.ws = ws;
        ws.onopen = () => setLive(true, "LIVE WS");
        ws.onmessage = () => syncSnapshot();
        ws.onclose = () => {
          setLive(false, "RECONNECTING");
          setTimeout(connectWebSocket, 4000);
        };
      } catch (_) {
        setLive(false, "OFFLINE");
      }
    }

    function escapeHtml(s) {
      return String(s || "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
    }

    function renderTodos(todos) {
      const root = $("#todosList");
      if (!todos.length) {
        root.innerHTML = `<div class="sub">No Boss tasks assigned yet.</div>`;
        return;
      }
      root.innerHTML = todos.map((t) => `
        <div class="item">
          <div class="item-top">
            <strong>#${t.id} ${escapeHtml(t.title)}</strong>
            <span class="badge ${t.status}">${t.status}</span>
          </div>
          <div class="sub">Priority: ${t.priority} · ${t.category}</div>
          ${t.result_summary ? `<div class="result-box">${escapeHtml(t.result_summary)}</div>` : ""}
          ${t.status === "queued" ? `<button class="chip" onclick="window.__runTodo(${t.id})">▶ Run on PC</button>` : ""}
        </div>
      `).join("");
    }

    function renderReminders(rems) {
      const root = $("#remindersList");
      if (!rems.length) {
        root.innerHTML = `<div class="sub">No reminders synced.</div>`;
        return;
      }
      root.innerHTML = rems.map((r) => `
        <div class="item">
          <div class="item-top">
            <strong>${escapeHtml(r.title)}</strong>
            <span class="badge ${r.status}">${r.status}</span>
          </div>
          <div class="sub">${escapeHtml(r.remind_at)}</div>
        </div>
      `).join("");
    }

    window.__runTodo = async (id) => {
      try {
        const res = await fetch(`${baseUrl()}/api/phone/todos/${id}/run`, { method: "POST", headers: headers() });
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        toast(`Executed #${id} on PC`);
        syncSnapshot();
      } catch (err) {
        toast(`Run failed: ${err.message}`);
      }
    };

    $$("nav button").forEach((btn) => {
      btn.addEventListener("click", () => {
        $$("nav button").forEach((b) => b.classList.remove("active"));
        btn.classList.add("active");
        $$(".pane").forEach((p) => p.classList.remove("active"));
        $(`#pane-${btn.dataset.tab}`).classList.add("active");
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

    $("#assignBtn").addEventListener("click", async () => {
      const title = $("#assignTitle").value.trim();
      if (!title) return toast("Enter a title first");
      if (!state.phoneToken) return toast("Set pairing token in Proxy/Pair tab");
      const check = validateSecureEndpoint(baseUrl());
      if (!check.ok) return toast(check.reason);
      try {
        const body = state.kind === "reminder"
          ? { kind: "reminder", title, remind_at: $("#remindWhen").value.trim() }
          : {
              kind: "todo",
              title,
              instruction: $("#assignInstruction").value.trim() || title,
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
        $("#assignInstruction").value = "";
        toast(state.kind === "reminder" ? "Reminder synced to PC!" : "Task assigned & synced to PC!");
        syncSnapshot();
      } catch (err) {
        toast(`Failed: ${err.message}`);
      }
    });

    $("#savePairBtn").addEventListener("click", () => {
      const candidate = $("#serverUrl").value.trim() || window.location.origin;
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
      toast("Saved secure pairing config");
      syncSnapshot();
      connectWebSocket();
    });

    $("#refreshBtn").addEventListener("click", syncSnapshot);

    $("#serverUrl").value = state.serverUrl;
    $("#phoneToken").value = state.phoneToken;
    $("#proxyAuth").value = state.proxyAuth;
    syncSnapshot();
    connectWebSocket();
  })();
}

if (typeof module !== "undefined" && module.exports) {
  module.exports = { validateSecureEndpoint };
}
