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
      conversationId: localStorage.getItem("sara_conv_id") ? Number(localStorage.getItem("sara_conv_id")) : null,
      kind: "todo",
      handsFree: false,
      autoSpeak: true,
      listening: false,
      ws: null,
      cachedSnapshot: JSON.parse(localStorage.getItem("sara_cached_snapshot") || "{}"),
    };

    setTimeout(() => {
      $("#splash")?.classList.add("hide");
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
        toast("Connected! SARA AGENT ON PHONE is Live.");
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

    function speakText(text) {
      if (!state.autoSpeak || !("speechSynthesis" in window)) return;
      try {
        window.speechSynthesis.cancel();
        const u = new SpeechSynthesisUtterance(String(text || "").replace(/[*_`#]/g, "").slice(0, 500));
        const voices = window.speechSynthesis.getVoices?.() || [];
        const bright = voices.find((v) => /zira|hazel|jenny|aria|female/i.test(v.name)) || voices[0];
        if (bright) u.voice = bright;
        u.rate = 1.12;
        u.pitch = 1.28;
        window.speechSynthesis.speak(u);
      } catch (_) {}
    }

    function playBase64Wav(b64) {
      if (!b64) return false;
      try {
        const bin = atob(b64);
        const bytes = new Uint8Array(bin.length);
        for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
        const blob = new Blob([bytes], { type: "audio/wav" });
        const url = URL.createObjectURL(blob);
        const audio = new Audio(url);
        audio.onended = () => URL.revokeObjectURL(url);
        audio.play().catch(() => {});
        return true;
      } catch (_) {
        return false;
      }
    }

    function updateStorageStats() {
      const snap = state.cachedSnapshot || {};
      const box = $("#storageStats");
      if (!box) return;
      box.textContent =
        `Cached Offline Data:\n` +
        `• Boss Tasks: ${(snap.boss_todos || []).length}\n` +
        `• PC Tasks: ${(snap.tasks || []).length}\n` +
        `• Reminders: ${(snap.reminders || []).length}\n` +
        `• Guild Messages: ${(snap.guild_messages || []).length}\n` +
        `• Chat Sessions: ${(snap.conversations || []).length}`;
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
        renderSnapshot(state.cachedSnapshot);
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
        state.cachedSnapshot = data;
        localStorage.setItem("sara_cached_snapshot", JSON.stringify(data));
        renderSnapshot(data);
        if ($("#hostLabel")) $("#hostLabel").textContent = baseUrl().replace(/^https?:\/\//, "");
        if (!state.ws || state.ws.readyState !== 1) setLive(true, "SYNCED");
        if (!state._lastDevPush || Date.now() - state._lastDevPush > 30000) {
          state._lastDevPush = Date.now();
          reportPhoneDevice();
        }
        syncProTelemetry();
      } catch (_) {
        setLive(false, "OFFLINE");
        renderSnapshot(state.cachedSnapshot);
      }
    }

    function renderSnapshot(data) {
      const sig = JSON.stringify({
        b: data.boss_todos || [],
        t: data.tasks || [],
        r: data.reminders || [],
        g: data.guild_messages || [],
        c: data.conversations || [],
        p: data.boss_profile || {},
      });
      if (sig === state._lastSnapSig) return;
      state._lastSnapSig = sig;
      const bp = data.boss_profile || {};
      if ($("#bossProfileMini")) {
        $("#bossProfileMini").textContent = bp.preferred_address
          ? `Boss: ${bp.preferred_address} · ${bp.timezone || "IST"} · ${bp.primary_currency_pair || "USD→INR"}`
          : "Boss Brain Active";
      }
      renderTodos(data.boss_todos || [], data.tasks || []);
      renderReminders(data.reminders || []);
      renderGuild(data.guild_messages || []);
      renderSessions(data.conversations || []);
      updateStorageStats();
    }

    async function detectPhoneDetails() {
      // 1. Prefer native Capacitor Device plugin inside Android APK for genuine hardware details
      const capDev = window.Capacitor?.Plugins?.Device;
      if (capDev?.getInfo) {
        try {
          const info = await capDev.getInfo();
          const bat = capDev.getBatteryInfo ? await capDev.getBatteryInfo() : {};
          const mfg = (info.manufacturer || "").trim();
          const mdl = (info.model || info.name || "Android").trim();
          const brandName = mfg ? `${mfg.charAt(0).toUpperCase() + mfg.slice(1)} ${mdl}` : mdl;
          const pct = typeof bat.batteryLevel === "number" ? `${Math.round(bat.batteryLevel * 100)}%${bat.isCharging ? " ⚡" : ""}` : "--";
          const network = navigator.connection ? (navigator.connection.effectiveType || "Wi-Fi") : (navigator.onLine ? "Wi-Fi" : "Offline");
          return {
            device_name: brandName,
            device_model: mdl,
            manufacturer: mfg,
            os_version: `${info.operatingSystem || "Android"} ${info.osVersion || ""}`.trim(),
            battery: pct,
            network,
            ram_gb: navigator.deviceMemory ? `${navigator.deviceMemory} GB` : "--",
            screen: `${window.screen.width}x${window.screen.height}`,
          };
        } catch (_) {}
      }

      // 2. High-entropy browser fallback (Chrome /mobile/)
      const ua = navigator.userAgent || "";
      const androidVer = (ua.match(/Android\s+([0-9.]+)/i) || [])[1];
      let model = (ua.match(/Android[^;)]*;\s*([^;)]+?)(?:\s+Build\/|[;)])/i) || [])[1] || "";
      if (navigator.userAgentData?.getHighEntropyValues) {
        try {
          const hi = await navigator.userAgentData.getHighEntropyValues(["model", "platformVersion"]);
          if (hi.model) model = hi.model;
        } catch (_) {}
      }
      model = (model || "Android Mobile").trim();
      if (model === "K") model = "Android Mobile";
      let name = model;
      if (/^SM-/i.test(model)) name = `Samsung ${model}`;
      else if (/pixel/i.test(model)) name = `Google ${model}`;

      let battery = "--";
      if (navigator.getBattery) {
        try {
          const b = await navigator.getBattery();
          battery = `${Math.round(b.level * 100)}%${b.charging ? " ⚡" : ""}`;
        } catch (_) {}
      }
      const network = navigator.connection ? (navigator.connection.effectiveType || "Wi-Fi") : (navigator.onLine ? "Wi-Fi" : "Offline");
      return {
        device_name: name,
        device_model: model,
        manufacturer: "",
        os_version: androidVer ? `Android ${androidVer}` : "Android",
        battery,
        network,
        ram_gb: navigator.deviceMemory ? `${navigator.deviceMemory} GB` : "--",
        screen: `${window.screen.width}x${window.screen.height}`,
      };
    }

    async function reportPhoneDevice() {
      if (!state.phoneToken) return;
      const check = validateSecureEndpoint(baseUrl());
      if (!check.ok) return;
      try {
        const info = await detectPhoneDetails();
        await fetch(`${baseUrl()}/api/phone/device`, {
          method: "POST",
          headers: headers(),
          body: JSON.stringify(info),
        });
      } catch (_) {}
    }

    async function connectWebSocket() {
      if (!state.phoneToken) return;
      const check = validateSecureEndpoint(baseUrl());
      if (!check.ok) return;
      if (state.ws && (state.ws.readyState === 0 || state.ws.readyState === 1)) return;
      clearTimeout(state._wsReconnect);
      try {
        clearInterval(state._wsPing);
        const info = await detectPhoneDetails();
        const wsBase = baseUrl().replace(/^http:/i, "ws:").replace(/^https:/i, "wss:");
        const qs = new URLSearchParams({
          token: state.phoneToken,
          client: "phone",
          device_name: info.device_name,
          device_model: info.device_model,
          os_version: info.os_version,
        });
        const ws = new WebSocket(`${wsBase}/api/phone/ws/live?${qs.toString()}`);
        state.ws = ws;
        ws.onopen = () => {
          setLive(true, "LIVE WS");
          reportPhoneDevice();
          state._wsPing = setInterval(() => {
            if (ws.readyState === 1) ws.send("ping");
          }, 20000);
        };
        ws.onmessage = (ev) => {
          try {
            const msg = JSON.parse(ev.data || "{}");
            if (msg.event === "phone.request_device") {
              reportPhoneDevice();
              return;
            }
            if (msg.event === "pong" || msg.event === "ping" || msg.event === "connected" || msg.event === "phone.connected" || msg.event === "phone.disconnected") {
              return;
            }
            if (msg.event === "guild.message" && msg.data?.sender === "pc") {
              toast(`⚔ Guild (PC): ${msg.data.body}`);
            }
          } catch (_) {}
          syncSnapshot();
        };
        ws.onclose = () => {
          clearInterval(state._wsPing);
          state.ws = null;
          setLive(false, "RECONNECTING");
          clearTimeout(state._wsReconnect);
          state._wsReconnect = setTimeout(connectWebSocket, 5000);
        };
      } catch (_) {
        setLive(false, "OFFLINE");
      }
    }

    function renderSessions(convs) {
      const sel = $("#sessionSelect");
      if (!sel) return;
      const current = state.conversationId ? String(state.conversationId) : "";
      sel.innerHTML = `<option value="">New Session</option>` +
        convs.map((c) => `<option value="${c.id}">${escapeHtml(c.title)}</option>`).join("");
      sel.value = current;
    }

    async function loadSessionMessages(convId) {
      const stream = $("#phoneChatStream");
      if (!stream) return;
      if (!convId) {
        stream.innerHTML = `<div class="bubble assistant"><div class="bubble-meta">SARA // PRO</div>New session ready, Boss.</div>`;
        return;
      }
      try {
        const res = await fetch(`${baseUrl()}/api/phone/conversations/${convId}/messages`, { headers: headers() });
        if (!res.ok) return;
        const msgs = await res.json();
        stream.innerHTML = msgs.map((m) => `
          <div class="bubble ${m.role === "user" ? "user" : "assistant"}">
            <div class="bubble-meta">${m.role === "user" ? "BOSS" : `SARA (${escapeHtml(m.model_used || "local")})`}</div>
            ${escapeHtml(m.content)}
          </div>
        `).join("") || `<div class="bubble assistant">Empty session.</div>`;
        stream.scrollTop = stream.scrollHeight;
      } catch (_) {}
    }

    function appendChatBubble(role, text, meta) {
      const stream = $("#phoneChatStream");
      if (!stream) return;
      const div = document.createElement("div");
      div.className = `bubble ${role}`;
      div.innerHTML = `<div class="bubble-meta">${escapeHtml(meta)}</div>${escapeHtml(text)}`;
      stream.appendChild(div);
      stream.scrollTop = stream.scrollHeight;
    }

    async function sendChatMessage(rawText, fromVoice = false) {
      const text = String(rawText || "").trim();
      if (!text) return toast("Enter a message first");
      if (!state.phoneToken) return toast("Pair token in Pro tab first");
      const check = validateSecureEndpoint(baseUrl());
      if (!check.ok) return toast(check.reason);

      appendChatBubble("user", text, "BOSS");
      if ($("#phoneChatInput")) $("#phoneChatInput").value = "";
      if (fromVoice && $("#voiceTranscriptBox")) {
        $("#voiceTranscriptBox").textContent = `You: "${text}"\nThinking...`;
      }
      try {
        const ep = fromVoice ? "/api/phone/voice" : "/api/phone/chat";
        const res = await fetch(`${baseUrl()}${ep}`, {
          method: "POST",
          headers: headers(),
          body: JSON.stringify({ message: text, conversation_id: state.conversationId }),
        });
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        const data = await res.json();
        state.conversationId = data.conversation_id;
        localStorage.setItem("sara_conv_id", String(data.conversation_id));
        appendChatBubble("assistant", data.reply || "Done.", `SARA (${data.model_used || "local"})`);
        if (fromVoice && $("#voiceTranscriptBox")) {
          $("#voiceTranscriptBox").textContent = `SARA: ${data.reply}`;
        }
        if (state.autoSpeak) {
          if (!playBase64Wav(data.audio_wav_b64)) speakText(data.reply);
        }
        syncSnapshot();
      } catch (err) {
        appendChatBubble("assistant", `Error: ${err.message}`, "SYSTEM");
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
            <div class="brand-host">Boss Task · ${t.priority}</div>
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
            ${tk.status !== "done" ? `<button class="chip" data-done-task="${tk.id}">✓ Mark Done</button>` : ""}
          </div>
        `);
      }
      root.innerHTML = cards.length ? cards.join("") : `<div class="brand-host">No tasks assigned yet.</div>`;
      $$("[data-run-id]").forEach((btn) => btn.addEventListener("click", () => runTodo(Number(btn.dataset.runId))));
      $$("[data-done-task]").forEach((btn) => btn.addEventListener("click", () => markTaskDone(Number(btn.dataset.doneTask))));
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

    async function runTodo(id) {
      try {
        const res = await fetch(`${baseUrl()}/api/phone/todos/${id}/run`, { method: "POST", headers: headers() });
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        toast(`Executed #${id}`);
        syncSnapshot();
      } catch (err) {
        toast(`Run failed: ${err.message}`);
      }
    }

    async function markTaskDone(id) {
      try {
        const res = await fetch(`${baseUrl()}/api/phone/tasks/${id}/done`, { method: "POST", headers: headers() });
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        toast(`Task #${id} marked done`);
        syncSnapshot();
      } catch (err) {
        toast(`Failed: ${err.message}`);
      }
    }

    async function sendGuildMessage() {
      const input = $("#guildInput");
      const body = (input?.value || "").trim();
      if (!body) return;
      if (!state.phoneToken) return toast("Pair token in Pro tab first");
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

    function startVoiceRecognition(fromChat = false) {
      const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
      if (!SR) {
        return toast("Speech recognition unavailable in this WebView; use Chat input.");
      }
      const rec = new SR();
      rec.lang = $("#mobileVoiceLang")?.value || "en-US";
      rec.interimResults = false;
      state.listening = true;
      $("#voiceOrbBtn")?.classList.add("listening");
      if ($("#voiceStatusText")) $("#voiceStatusText").textContent = "Listening...";
      rec.onresult = (ev) => {
        const transcript = ev.results?.[0]?.[0]?.transcript || "";
        if (transcript) {
          sendChatMessage(transcript, !fromChat);
        }
      };
      rec.onerror = () => toast("Voice input stopped");
      rec.onend = () => {
        state.listening = false;
        $("#voiceOrbBtn")?.classList.remove("listening");
        if ($("#voiceStatusText")) $("#voiceStatusText").textContent = "Tap Orb to Command SARA";
        if (state.handsFree) setTimeout(() => startVoiceRecognition(false), 700);
      };
      rec.start();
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
      toast("Scanning Wi-Fi, Hotspot & Termux...");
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
            toast(`Found SARA at ${url}`);
            syncSnapshot();
            connectWebSocket();
            return;
          }
        } catch (_) {}
      }
      toast("No SARA server found. Enter PC IPv4 or start Termux server.");
    }

    async function updateTelemetry() {
      const el = $("#phoneTelemetry");
      if (!el) return;
      let batStr = "Battery: N/A";
      if (navigator.getBattery) {
        try {
          const b = await navigator.getBattery();
          batStr = `Battery: ${Math.round(b.level * 100)}%${b.charging ? " (Charging)" : ""}`;
        } catch (_) {}
      }
      const net = navigator.connection ? `${navigator.connection.effectiveType || "wifi"}` : (navigator.onLine ? "online" : "offline");
      el.textContent = `${batStr} · Network: ${net}`;
    }

    // Event Bindings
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

    $$("[data-rtime]").forEach((btn) => btn.addEventListener("click", () => { $("#remindWhen").value = btn.dataset.rtime; }));
    $$("[data-chat-chip]").forEach((btn) => btn.addEventListener("click", () => sendChatMessage(btn.dataset.chatChip)));
    $$("[data-voice-cmd]").forEach((btn) => btn.addEventListener("click", () => sendChatMessage(btn.dataset.voiceCmd, true)));

    $("#phoneChatSendBtn")?.addEventListener("click", () => sendChatMessage($("#phoneChatInput").value));
    $("#phoneChatInput")?.addEventListener("keydown", (e) => {
      if (e.key === "Enter") sendChatMessage($("#phoneChatInput").value);
    });
    $("#chatMicBtn")?.addEventListener("click", () => startVoiceRecognition(true));
    $("#voiceOrbBtn")?.addEventListener("click", () => startVoiceRecognition(false));

    $("#handsFreeBtn")?.addEventListener("click", () => {
      state.handsFree = !state.handsFree;
      $("#handsFreeBtn").textContent = `Hands-Free: ${state.handsFree ? "ON" : "OFF"}`;
      $("#handsFreeBtn").classList.toggle("active", state.handsFree);
    });
    $("#autoSpeakVoiceBtn")?.addEventListener("click", () => {
      state.autoSpeak = !state.autoSpeak;
      $("#autoSpeakVoiceBtn").textContent = `Voice Reply: ${state.autoSpeak ? "ON" : "OFF"}`;
      $("#autoSpeakVoiceBtn").classList.toggle("active", state.autoSpeak);
    });

    $("#sessionSelect")?.addEventListener("change", (e) => {
      state.conversationId = e.target.value ? Number(e.target.value) : null;
      if (state.conversationId) localStorage.setItem("sara_conv_id", String(state.conversationId));
      else localStorage.removeItem("sara_conv_id");
      loadSessionMessages(state.conversationId);
    });
    $("#newChatPhoneBtn")?.addEventListener("click", () => {
      state.conversationId = null;
      localStorage.removeItem("sara_conv_id");
      if ($("#sessionSelect")) $("#sessionSelect").value = "";
      loadSessionMessages(null);
    });

    $$("[data-guild-chip]").forEach((btn) => btn.addEventListener("click", () => {
      if ($("#guildInput")) $("#guildInput").value = btn.dataset.guildChip;
      sendGuildMessage();
    }));

    $("#guildSendBtn")?.addEventListener("click", sendGuildMessage);
    $("#guildInput")?.addEventListener("keydown", (e) => { if (e.key === "Enter") sendGuildMessage(); });

    $("#assignBtn")?.addEventListener("click", async () => {
      const title = $("#assignTitle").value.trim();
      if (!title) return toast("Enter a title first");
      if (!state.phoneToken) return toast("Pair token in Pro tab first");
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
        if ($("#assignInstruction")) $("#assignInstruction").value = "";
        toast(state.kind === "reminder" ? "Reminder synced!" : "Heavy task assigned & running!");
        syncSnapshot();
      } catch (err) {
        toast(`Failed: ${err.message}`);
      }
    });

    $("#modePcBtn")?.addEventListener("click", () => {
      $("#modePcBtn").classList.add("active");
      $("#modeTermuxBtn").classList.remove("active");
      $("#serverUrl").value = "http://10.136.133.69:8000";
    });
    $("#modeTermuxBtn")?.addEventListener("click", () => {
      $("#modeTermuxBtn").classList.add("active");
      $("#modePcBtn").classList.remove("active");
      $("#serverUrl").value = "http://127.0.0.1:8000";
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
      if (state.ws) { try { state.ws.close(); } catch (_) {} state.ws = null; }
      toast("Connecting live...");
      syncSnapshot();
      connectWebSocket();
    });

    $("#healPhoneBtn")?.addEventListener("click", async () => {
      toast("Running link diagnostics...");
      if (state.ws) { try { state.ws.close(); } catch (_) {} state.ws = null; }
      clearInterval(state._wsPing);
      try {
        const res = await fetch(`${baseUrl()}/api/phone/heal`, { method: "POST", headers: headers() });
        if (res.status === 401) {
          if ($("#diagText")) $("#diagText").textContent = "Token mismatch! Copy X-Sara-Phone-Token from PC Settings -> Phone Sync.";
          return toast("Bad token — check PC Settings -> Phone Sync");
        }
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        const d = await res.json();
        if ($("#diagText")) {
          $("#diagText").textContent = `Healthy! Server ${d.server_url} · Scheduler: ${d.scheduler_alive ? "ON" : "OFF"}`;
        }
        toast("Link healed & reconnecting!");
        syncSnapshot();
        connectWebSocket();
      } catch (_) {
        await autoFindPc();
      }
    });

    $("#exportBackupBtn")?.addEventListener("click", () => {
      const blob = new Blob([JSON.stringify(state.cachedSnapshot, null, 2)], { type: "application/json" });
      const a = document.createElement("a");
      a.href = URL.createObjectURL(blob);
      a.download = "sara-phone-backup.json";
      a.click();
      toast("Exported local backup JSON");
    });

    $("#clearCacheBtn")?.addEventListener("click", () => {
      localStorage.removeItem("sara_cached_snapshot");
      state.cachedSnapshot = {};
      renderSnapshot({});
      toast("Local cache cleared");
    });

    function hapticTap() {
      try {
        window.Capacitor?.Plugins?.Haptics?.impact?.({ style: "LIGHT" });
      } catch (_) {}
    }

    $("#runAllBossBtn")?.addEventListener("click", async () => {
      hapticTap();
      if (!state.phoneToken) return toast("Pair token in Pro tab first");
      try {
        const res = await fetch(`${baseUrl()}/api/phone/run-pending`, { method: "POST", headers: headers() });
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        const d = await res.json();
        toast(`Executed ${d.count || 0} queued Boss task(s)!`);
        syncSnapshot();
      } catch (err) {
        toast(`Run queue failed: ${err.message}`);
      }
    });

    $("#pastePairBtn")?.addEventListener("click", async () => {
      hapticTap();
      try {
        let clipText = "";
        if (window.Capacitor?.Plugins?.Clipboard?.read) {
          const r = await window.Capacitor.Plugins.Clipboard.read();
          clipText = r?.value || "";
        } else if (navigator.clipboard?.readText) {
          clipText = await navigator.clipboard.readText();
        }
        clipText = (clipText || "").trim();
        if (!clipText) return toast("Clipboard is empty");
        if (clipText.startsWith("{")) {
          const parsed = JSON.parse(clipText);
          if (parsed.serverUrl) $("#serverUrl").value = parsed.serverUrl;
          if (parsed.token) $("#phoneToken").value = parsed.token;
          toast("Pasted QR pairing JSON!");
        } else {
          $("#phoneToken").value = clipText;
          toast("Pasted pairing token!");
        }
      } catch (_) {
        toast("Paste manually into the token box.");
      }
    });

    async function syncProTelemetry() {
      if (!state.phoneToken) return;
      const check = validateSecureEndpoint(baseUrl());
      if (!check.ok) return;
      try {
        const [telRes, agRes, appRes] = await Promise.all([
          fetch(`${baseUrl()}/api/pro/telemetry`, { headers: headers() }),
          fetch(`${baseUrl()}/api/agents/status`, { headers: headers() }),
          fetch(`${baseUrl()}/api/approvals?status=pending`, { headers: headers() }),
        ]);
        if (telRes.ok) {
          const tel = await telRes.json();
          const gpuTxt = tel.gpu?.available ? ` · RTX ${tel.gpu.utilization_percent}%` : "";
          if ($("#proTickerCpu")) $("#proTickerCpu").textContent = `CPU ${tel.cpu_percent}%${gpuTxt} · RAM ${tel.ram_used_gb}G`;
          if ($("#proTickerFx")) $("#proTickerFx").textContent = `USD→INR ₹${Number(tel.fx_usd_inr || 84.5).toFixed(2)}`;
          if ($("#mobileGpuSummary")) {
            $("#mobileGpuSummary").textContent = tel.gpu?.available
              ? `RTX 4050 ${tel.gpu.utilization_percent}% · ${tel.gpu.temperature_c}°C`
              : `CPU ${tel.cpu_percent}%`;
          }
        }
        try {
          const [finRes, stoRes, digRes, mmRes, mbRes, secRes] = await Promise.all([
            fetch(`${baseUrl()}/api/finance/summary`, { headers: headers() }),
            fetch(`${baseUrl()}/api/system/storage`, { headers: headers() }),
            fetch(`${baseUrl()}/api/phone/digest`, { headers: headers() }),
            fetch(`${baseUrl()}/api/monitoring/models`, { headers: headers() }),
            fetch(`${baseUrl()}/api/finance/money-basics`, { headers: headers() }),
            fetch(`${baseUrl()}/api/security/llm-review`, { headers: headers() }),
          ]);
          if (finRes.ok && $("#mobileFinanceBalance")) {
            const fin = await finRes.json();
            $("#mobileFinanceBalance").textContent = `Income ₹${Number(fin.total_income || 0).toFixed(0)} · Expense ₹${Number(fin.total_expense || 0).toFixed(0)} · Net ₹${Number(fin.net_balance || 0).toFixed(0)}`;
          }
          if (mmRes.ok && $("#proTickerTok")) {
            const mm = await mmRes.json();
            $("#proTickerTok").textContent = `${mm.avg_tokens_per_sec || 0} tok/s`;
          }
          if (mbRes.ok && $("#mobileMoneyBasicsBar")) {
            const mb = await mbRes.json();
            const r = mb.rule_50_30_20;
            $("#mobileMoneyBasicsBar").textContent = `50/30/20: ₹${r.needs.target.toFixed(0)} / ₹${r.wants.target.toFixed(0)} / ₹${r.savings.target.toFixed(0)} · 5Y SIP ₹${mb.sip_projection.future_value.toFixed(0)}`;
          }
          if (secRes.ok && $("#mobileSafetyBadge")) {
            const sec = await secRes.json();
            $("#mobileSafetyBadge").textContent = `GRADE ${sec.grade || "A+"}`;
          }
          if (stoRes.ok && $("#mobileStorageGuardBox")) {
            const st = await stoRes.json();
            $("#mobileStorageGuardBox").textContent = `PC AI Stack: ${st.active_stack_gb} GB / ${st.budget_gb} GB (${st.usage_pct}%) · Backups: ${st.backups_mb} MB`;
          }
          if (digRes.ok && $("#mobilePhoneDigestBox")) {
            const dig = await digRes.json();
            $("#mobilePhoneDigestBox").textContent = dig.summary || "Inbox calm.";
          }
        } catch (_) {}
        if (agRes.ok) {
          const ag = await agRes.json();
          const grid = $("#mobileAgentGrid");
          if (grid) {
            grid.innerHTML = (ag.agents || []).map((a) => `
              <button type="button" class="agent-pill" data-mob-agent="${escapeHtml(a.id)}">
                <div style="font-size:11px;font-weight:800;color:#e6efff;">${escapeHtml(a.name)}</div>
                <div style="font-size:10px;color:#60a5fa;text-transform:uppercase;">${escapeHtml(a.status)} · ${a.dispatch_count || 0}</div>
              </button>
            `).join("");
            $$("[data-mob-agent]").forEach((btn) => btn.addEventListener("click", async () => {
              const aid = btn.dataset.mobAgent;
              toast(`Running ${aid}...`);
              const r = await fetch(`${baseUrl()}/api/agents/dispatch`, {
                method: "POST",
                headers: headers(),
                body: JSON.stringify({ agent_id: aid, instruction: "Give quick status summary" }),
              });
              if (r.ok) {
                const d = await r.json();
                toast(`${aid}: ${String(d.output || "done").slice(0, 70)}`);
                syncProTelemetry();
              }
            }));
          }
        }
        if (appRes.ok) {
          const items = await appRes.json();
          const box = $("#mobileApprovalsList");
          if (box) {
            if (!items.length) {
              box.innerHTML = `<div class="brand-host">No Level 3 approvals pending on PC.</div>`;
            } else {
              box.innerHTML = items.map((it) => `
                <div class="item">
                  <div style="font-size:12px;font-weight:700;">${escapeHtml(it.summary || it.description || it.tool_name)}</div>
                  <div class="row">
                    <button type="button" class="chip active mob-approve" data-id="${it.id}">Approve L3</button>
                    <button type="button" class="chip mob-reject" data-id="${it.id}">Reject</button>
                  </div>
                </div>
              `).join("");
              $$(".mob-approve").forEach((b) => b.addEventListener("click", async () => {
                await fetch(`${baseUrl()}/api/approvals/${b.dataset.id}/approve`, { method: "POST", headers: headers() });
                toast("Level 3 action approved!");
                syncProTelemetry();
              }));
              $$(".mob-reject").forEach((b) => b.addEventListener("click", async () => {
                await fetch(`${baseUrl()}/api/approvals/${b.dataset.id}/reject`, { method: "POST", headers: headers() });
                toast("Level 3 action rejected");
                syncProTelemetry();
              }));
            }
          }
        }
      } catch (_) {}
    }

    function initMobileSpectrum() {
      const box = $("#mobileSpectrumBars");
      if (!box) return;
      box.innerHTML = Array.from({ length: 16 }, () => `<div class="spec-bar" style="height:22%"></div>`).join("");
      setInterval(() => {
        const amp = state.listening ? 0.9 : 0.25;
        const t = Date.now() / 220;
        $$("#mobileSpectrumBars .spec-bar").forEach((bar, i) => {
          const h = Math.round(Math.max(15, Math.min(95, (Math.sin(t + i * 0.6) * 0.5 + 0.5) * 90 * amp + 14)));
          bar.style.height = `${h}%`;
        });
      }, 170);
    }

    $("#mobileRunPipelineBtn")?.addEventListener("click", async () => {
      if (!state.phoneToken) return toast("Pair token in Pro tab first");
      toast("Running MK-V Multi-Agent Pipeline on PC...");
      try {
        const res = await fetch(`${baseUrl()}/api/agents/pipeline`, {
          method: "POST",
          headers: headers(),
          body: JSON.stringify({
            steps: [
              { agent_id: "memory_agent", instruction: "SARA" },
              { agent_id: "code_agent", instruction: "Check git workspace status" },
              { agent_id: "boss_brain", instruction: "Sync mobile pipeline status" },
            ],
          }),
        });
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        const d = await res.json();
        toast(`Pipeline finished (${d.pipeline_steps} steps)!`);
        syncProTelemetry();
      } catch (err) {
        toast(`Pipeline failed: ${err.message}`);
      }
    });

    $("#mobileClearApprovalsBtn")?.addEventListener("click", async () => {
      if (!state.phoneToken) return toast("Pair token in Node tab first");
      try {
        const res = await fetch(`${baseUrl()}/api/approvals/clear`, { method: "POST", headers: headers() });
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        const d = await res.json();
        toast(`Cleared ${d.cleared || 0} pending approval(s)`);
        syncProTelemetry();
      } catch (err) {
        toast(`Clear failed: ${err.message}`);
      }
    });

    $("#mobileSnapPcBtn")?.addEventListener("click", async () => {
      if (!state.phoneToken) return toast("Pair token in Pro tab first");
      try {
        const res = await fetch(`${baseUrl()}/api/pro/screen-vision/capture`, { method: "POST", headers: headers() });
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        toast("Captured PC Screen-Vision frame!");
      } catch (err) {
        toast(`Snap failed: ${err.message}`);
      }
    });

    async function syncPlaneWorks() {
      const box = $("#mobilePlaneList");
      if (!box || !state.phoneToken) return;
      try {
        const [stRes, wRes] = await Promise.all([
          fetch(`${baseUrl()}/api/plane/status`, { headers: headers() }),
          fetch(`${baseUrl()}/api/plane/works`, { headers: headers() }),
        ]);
        if (!wRes.ok) return;
        const st = stRes.ok ? await stRes.json() : { mode: "local_clone" };
        const works = await wRes.json();
        if (!Array.isArray(works) || !works.length) {
          box.innerHTML = `<div class="brand-host">No Plane works yet (${escapeHtml(st.mode || "local_clone")}). Add one above!</div>`;
          return;
        }
        box.innerHTML = works.slice(0, 8).map((w) => `
          <div class="item">
            <div class="item-top">
              <strong>${escapeHtml(w.sequence_id || "SARA")} · ${escapeHtml(w.title)}</strong>
              <span class="badge">${escapeHtml(w.category || "Engineering")}</span>
            </div>
            <div class="muted">${escapeHtml(w.state || "backlog")} · ${escapeHtml(w.priority || "medium")}</div>
          </div>
        `).join("");
      } catch (_) {}
    }

    $("#mobilePlaneAddBtn")?.addEventListener("click", async () => {
      if (!state.phoneToken) return toast("Pair token in Node tab first");
      const inp = $("#mobilePlaneInput");
      const title = (inp?.value || "").trim();
      if (!title) return;
      inp.value = "";
      try {
        const res = await fetch(`${baseUrl()}/api/plane/works`, {
          method: "POST",
          headers: headers(),
          body: JSON.stringify({ title, priority: "medium" }),
        });
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        const d = await res.json();
        toast(`Added [${d.category}] ${d.sequence_id}`);
        syncPlaneWorks();
      } catch (err) {
        toast(`Add work failed: ${err.message}`);
      }
    });

    $("#mobilePlaneCatBtn")?.addEventListener("click", async () => {
      if (!state.phoneToken) return toast("Pair token in Node tab first");
      try {
        const res = await fetch(`${baseUrl()}/api/plane/categorize`, { method: "POST", headers: headers() });
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        const d = await res.json();
        toast(`Categorized ${d.recategorized || 0} works (+${d.imported || 0} imported)`);
        syncPlaneWorks();
      } catch (err) {
        toast(`Categorize failed: ${err.message}`);
      }
    });

    $("#mobilePlaneSyncBtn")?.addEventListener("click", async () => {
      if (!state.phoneToken) return toast("Pair token in Node tab first");
      try {
        const res = await fetch(`${baseUrl()}/api/plane/sync`, { method: "POST", headers: headers() });
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        const d = await res.json();
        toast(`Plane sync (${d.mode}): ${d.message || "OK"}`);
        syncPlaneWorks();
      } catch (err) {
        toast(`Plane sync failed: ${err.message}`);
      }
    });

    $("#mobileFinLogBtn")?.addEventListener("click", async () => {
      if (!state.phoneToken) return toast("Pair token in Node tab first");
      const amount = Number($("#mobileFinAmount")?.value || 0);
      const description = ($("#mobileFinDesc")?.value || "").trim();
      if (amount <= 0 || !description) return toast("Enter amount and note");
      try {
        const res = await fetch(`${baseUrl()}/api/finance/transactions`, {
          method: "POST",
          headers: headers(),
          body: JSON.stringify({ kind: "expense", amount, description }),
        });
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        $("#mobileFinAmount").value = "";
        $("#mobileFinDesc").value = "";
        toast("Logged expense on PC ledger!");
        syncProTelemetry();
      } catch (err) {
        toast(`Finance log failed: ${err.message}`);
      }
    });

    $("#mobileEcoMemBtn")?.addEventListener("click", async () => {
      if (!state.phoneToken) return toast("Pair token in Pro tab first");
      try {
        const res = await fetch(`${baseUrl()}/api/system/memory-optimize`, {
          method: "POST",
          headers: headers(),
          body: JSON.stringify({ enabled: true, eco_mic: true }),
        });
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        const d = await res.json();
        toast(`Eco-Mic + RAM trimmed: ${d.before_rss_mb} -> ${d.after_rss_mb} MB`);
        syncProTelemetry();
      } catch (err) {
        toast(`Eco optimize failed: ${err.message}`);
      }
    });

    $("#mobileEncBackupBtn")?.addEventListener("click", async () => {
      if (!state.phoneToken) return toast("Pair token in Pro tab first");
      try {
        const res = await fetch(`${baseUrl()}/api/system/backup/encrypted`, { method: "POST", headers: headers(), body: JSON.stringify({}) });
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        const d = await res.json();
        toast(`AES-256 Vault saved: ${d.filename}`);
        syncProTelemetry();
      } catch (err) {
        toast(`Encrypted backup failed: ${err.message}`);
      }
    });

    $("#mobileDocSearchBtn")?.addEventListener("click", async () => {
      if (!state.phoneToken) return toast("Pair token in Pro tab first");
      const q = ($("#mobileDocSearchInput")?.value || "").trim();
      if (!q) return;
      try {
        const res = await fetch(`${baseUrl()}/api/docs/search?q=${encodeURIComponent(q)}&limit=3`, { headers: headers() });
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        const d = await res.json();
        if ($("#mobileDocResults")) {
          $("#mobileDocResults").textContent = (d.results || []).length
            ? d.results.map((r) => `[${r.filename}] ${r.excerpt.slice(0, 90)}`).join(" | ")
            : "No doc matches found.";
        }
      } catch (err) {
        toast(`Doc search failed: ${err.message}`);
      }
    });

    $("#mobileBackupNowBtn")?.addEventListener("click", async () => {
      if (!state.phoneToken) return toast("Pair token in Pro tab first");
      try {
        const res = await fetch(`${baseUrl()}/api/system/backup`, { method: "POST", headers: headers() });
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        const d = await res.json();
        toast(`Saved safe backup: ${d.filename}`);
        syncProTelemetry();
      } catch (err) {
        toast(`Backup failed: ${err.message}`);
      }
    });

    $("#mobilePruneBtn")?.addEventListener("click", async () => {
      if (!state.phoneToken) return toast("Pair token in Pro tab first");
      try {
        const res = await fetch(`${baseUrl()}/api/system/storage/prune`, { method: "POST", headers: headers() });
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        const d = await res.json();
        toast(`Pruned ${d.deleted_screenshots || 0} shots (${d.storage?.active_stack_gb || "--"} GB used)`);
        syncProTelemetry();
      } catch (err) {
        toast(`Prune failed: ${err.message}`);
      }
    });

    $("#mobileSafetyScanBtn")?.addEventListener("click", async () => {
      if (!state.phoneToken) return toast("Pair token in Node tab first");
      const raw = ($("#mobileSafetyUrlInput")?.value || "").trim();
      if (!raw) return toast("Enter a URL or message to scan");
      try {
        const isUrl = /^https?:\/\//i.test(raw) || (!raw.includes(" ") && raw.includes("."));
        const res = await fetch(`${baseUrl()}${isUrl ? "/api/safety/check-url" : "/api/safety/check-message"}`, {
          method: "POST",
          headers: headers(),
          body: JSON.stringify(isUrl ? { url: raw } : { text: raw }),
        });
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        const d = await res.json();
        const detail = (d.reasons || d.findings || []).join("; ");
        if ($("#mobileSafetyResult")) {
          $("#mobileSafetyResult").textContent = `[${String(d.verdict).toUpperCase()} · ${d.risk_score}/100] ${detail}`;
        }
        toast(`Safety Scan: ${String(d.verdict).toUpperCase()}`);
      } catch (err) {
        toast(`Safety scan failed: ${err.message}`);
      }
    });

    $("#mobileVoiceSwitchBtn")?.addEventListener("click", async () => {
      if (!state.phoneToken) return toast("Pair token in Node tab first");
      const raw = ($("#mobileVoiceModelSelect")?.value || "piper|en_US-kristin-medium").split("|");
      try {
        const res = await fetch(`${baseUrl()}/api/voice/switch`, {
          method: "POST",
          headers: headers(),
          body: JSON.stringify({ engine: raw[0], voice_name: raw[1] }),
        });
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        const d = await res.json();
        toast(`Switched voice: ${d.voice_name} (${d.engine})`);
      } catch (err) {
        toast(`Voice switch failed: ${err.message}`);
      }
    });

    $("#mobileVoiceTestAllBtn")?.addEventListener("click", async () => {
      if (!state.phoneToken) return toast("Pair token in Node tab first");
      toast("Testing all PC voice models...");
      try {
        const res = await fetch(`${baseUrl()}/api/voice/test-all`, {
          method: "POST",
          headers: headers(),
          body: JSON.stringify({ include_all_kokoro: true, verify_stt_roundtrip: true }),
        });
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        const d = await res.json();
        if ($("#voiceTranscriptBox")) {
          $("#voiceTranscriptBox").textContent = `Voice Check: ${d.passed_voices}/${d.total_voices} passed (${d.pass_rate}%) · STT: ${d.stt_roundtrip?.transcript || "OK"}`;
        }
        toast(`All voices: ${d.passed_voices}/${d.total_voices} PASS`);
      } catch (err) {
        toast(`Test failed: ${err.message}`);
      }
    });

    $("#mobileDeepSweepBtn")?.addEventListener("click", async () => {
      if (!state.phoneToken) return toast("Pair token in Node tab first");
      try {
        const res = await fetch(`${baseUrl()}/api/system/cache-sweep`, {
          method: "POST",
          headers: headers(),
          body: JSON.stringify({ evict_ollama: true, clean_logs: true }),
        });
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        const d = await res.json();
        try { localStorage.removeItem("sara_mobile_cache_v1"); } catch (_) {}
        toast(`Deep Sweep: reclaimed ${d.reclaimed_mb || 0} MB · RSS ${d.memory_trim?.after_rss_mb || "--"} MB`);
        syncProTelemetry();
      } catch (err) {
        toast(`Deep sweep failed: ${err.message}`);
      }
    });

    $("#autoFindBtn")?.addEventListener("click", autoFindPc);
    $("#refreshBtn")?.addEventListener("click", () => { syncSnapshot(); syncPlaneWorks(); });

    if ($("#serverUrl")) $("#serverUrl").value = state.serverUrl;
    if ($("#phoneToken")) $("#phoneToken").value = state.phoneToken;
    if ($("#proxyAuth")) $("#proxyAuth").value = state.proxyAuth;

    initMobileSpectrum();
    updateTelemetry();
    syncSnapshot();
    syncPlaneWorks();
    connectWebSocket();
    setInterval(() => {
      if (!state.ws || state.ws.readyState !== 1) syncSnapshot();
      syncPlaneWorks();
    }, 30000);
  })();
}

if (typeof module !== "undefined" && module.exports) {
  module.exports = { validateSecureEndpoint };
}
