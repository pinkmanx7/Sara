/* J.A.R.V.I.S. Clean HUD + Male Character Voice + Custom Sections */

const state = {
  activeView: "chat",
  activeProjectId: null,
  activeConversationId: null,
  activeSectionId: null,
  taskStatusFilter: "",
  projects: [],
  tasks: [],
  sections: [],
  autoSpeak: false,
  handsFreeLoop: false,
  voiceLoop: false,
  voiceLanguage: "auto",
  isListening: false,
  voiceSettings: {
    engine: "piper",
    voice_name: "en_US-hfc_male-medium",
    pitch: -3,
    rate: -1,
  },
  currentAudio: null,
  mediaRecorder: null,
  audioChunks: [],
  mediaStream: null,
};

const $ = (sel) => document.querySelector(sel);
const $$ = (sel) => Array.from(document.querySelectorAll(sel));

async function api(path, options = {}) {
  let res;
  try {
    res = await fetch(path, {
      headers: { "Content-Type": "application/json", ...(options.headers || {}) },
      ...options,
    });
  } catch (networkErr) {
    throw new Error(`SARA backend unreachable (${window.location.origin}). Ensure SARA service is running.`);
  }
  if (!res.ok) {
    let msg = `Request failed (${res.status})`;
    try {
      const err = await res.json();
      msg = err.detail || msg;
    } catch (_) {}
    throw new Error(msg);
  }
  return res.json();
}

function escapeHtml(text) {
  const div = document.createElement("div");
  div.textContent = text ?? "";
  return div.innerHTML;
}

function toast(message, kind = "info") {
  const container = $("#toastContainer");
  while (container.children.length >= 3) {
    container.firstElementChild.remove();
  }
  const el = document.createElement("div");
  el.className = `toast ${kind}`;
  el.innerHTML = `<span class="toast-dot"></span><span>${escapeHtml(message)}</span>`;
  container.appendChild(el);
  setTimeout(() => el.remove(), 2800);
}

/* ---------------- Voice Engine (Male Middle-Aged Character + STT) ---------------- */

const holoWaveState = {
  mode: "idle",
  intensity: "calm",
  micLevel: 0,
  demoTimer: null,
};

function setVoiceHudState(mode, title, sub) {
  holoWaveState.mode = mode || "idle";
  const coreBtn = $("#voice-core-btn");
  const badge = $("#header-voice-badge");
  const badgeLabel = $("#header-voice-label");
  const actionIcon = $("#voice-action-icon");
  const actionLabel = $("#voice-action-label");
  const heading = $("#voice-status-heading");
  const transcript = $("#voice-transcript");

  const orbState = mode === "thinking" ? "processing" : (["idle", "listening", "processing", "speaking", "error"].includes(mode) ? mode : "idle");
  if (coreBtn) {
    coreBtn.dataset.orbState = orbState;
    coreBtn.setAttribute("aria-pressed", String(orbState === "listening"));
  }
  const greetEl = $("#holoGreetingText");
  if (greetEl) {
    const hr = new Date().getHours();
    const part = hr < 12 ? "MORNING" : hr < 17 ? "AFTERNOON" : "EVENING";
    greetEl.textContent = `GOOD ${part}, PRASANNA`;
  }
  if (badgeLabel) {
    badgeLabel.textContent = orbState === "listening"
      ? "Listening"
      : orbState === "speaking"
        ? "Speaking"
        : orbState === "processing"
          ? "Processing"
          : orbState === "error"
            ? "Alert"
            : "Standby";
  }
  if (actionIcon) actionIcon.textContent = orbState === "listening" ? "mic_off" : "mic";
  if (actionLabel) actionLabel.textContent = orbState === "listening" ? "Pause Listening" : "Start Listening";

  const activeWave = orbState === "listening" || orbState === "speaking" || orbState === "processing";
  $$("#voice-core-btn rect").forEach((bar) => {
    bar.classList.toggle("eq-bar", activeWave);
    bar.classList.toggle("eq-bar-paused", !activeWave);
  });

  if (title && heading) heading.textContent = title;
  if (sub && transcript) transcript.textContent = sub;
}

function startHoloWaveEngine() {
  const canvas = $("#holoWaveCanvas");
  if (!canvas) return;
  const ctx = canvas.getContext("2d");
  let phase = 0;

  const resize = () => {
    const rect = canvas.parentElement.getBoundingClientRect();
    canvas.width = Math.max(400, Math.floor(rect.width));
    canvas.height = Math.max(300, Math.floor(rect.height));
  };
  resize();
  window.addEventListener("resize", resize);

  const render = () => {
    const w = canvas.width;
    const h = canvas.height;
    ctx.clearRect(0, 0, w, h);

    // Subtle holographic radial aura across full chat area
    const aura = ctx.createRadialGradient(w * 0.5, h * 0.45, 20, w * 0.5, h * 0.45, Math.max(w, h) * 0.6);
    aura.addColorStop(0, "rgba(56, 189, 248, 0.09)");
    aura.addColorStop(0.5, "rgba(129, 140, 248, 0.04)");
    aura.addColorStop(1, "rgba(5, 8, 17, 0)");
    ctx.fillStyle = aura;
    ctx.fillRect(0, 0, w, h);

    const mult = holoWaveState.intensity === "hyper" ? 1.55 : (holoWaveState.intensity === "calm" ? 0.65 : 1.0);
    const activeBoost = holoWaveState.mode === "listening"
      ? 1.6 + holoWaveState.micLevel * 2.8
      : (holoWaveState.mode === "speaking" ? 1.85 : (holoWaveState.mode === "thinking" ? 1.35 : 0.75));
    const ampBase = 24 * mult * activeBoost;
    const speed = (holoWaveState.mode === "idle" ? 0.025 : 0.068) * mult;
    phase += speed;

    const palette = holoWaveState.mode === "listening"
      ? ["rgba(244,63,94,0.34)", "rgba(251,113,133,0.22)", "rgba(56,189,248,0.18)", "rgba(244,63,94,0.12)", "rgba(129,140,248,0.10)"]
      : holoWaveState.mode === "speaking"
        ? ["rgba(16,185,129,0.36)", "rgba(56,189,248,0.26)", "rgba(129,140,248,0.18)", "rgba(52,211,153,0.12)", "rgba(56,189,248,0.09)"]
        : holoWaveState.mode === "thinking"
          ? ["rgba(245,158,11,0.34)", "rgba(56,189,248,0.24)", "rgba(129,140,248,0.16)", "rgba(245,158,11,0.10)", "rgba(56,189,248,0.08)"]
          : ["rgba(56,189,248,0.24)", "rgba(129,140,248,0.18)", "rgba(52,211,153,0.13)", "rgba(56,189,248,0.09)", "rgba(129,140,248,0.07)"];

    palette.forEach((stroke, idx) => {
      ctx.beginPath();
      ctx.strokeStyle = stroke;
      ctx.lineWidth = idx === 0 ? 2.2 : 1.3;
      const freq = 0.007 + idx * 0.003;
      const offset = phase * (1 + idx * 0.28);
      const yCenter = h * (0.28 + idx * 0.12);
      for (let x = 0; x <= w; x += 8) {
        const env = Math.sin((x / w) * Math.PI);
        const y = yCenter + Math.sin(x * freq + offset) * ampBase * (1 - idx * 0.12) * env;
        if (x === 0) ctx.moveTo(x, y);
        else ctx.lineTo(x, y);
      }
      ctx.stroke();
    });

    requestAnimationFrame(render);
  };
  requestAnimationFrame(render);

  $("#holoModeSelect")?.addEventListener("change", (e) => {
    holoWaveState.intensity = e.target.value;
    toast(`Hologram mode: ${e.target.value}`);
  });

  $("#demoWaveBtn")?.addEventListener("click", () => {
    clearTimeout(holoWaveState.demoTimer);
    setVoiceHudState("speaking", "3D Holographic Wave Demo", "Previewing live wavy voice resonance...");
    toast("Holographic 3D wave demo active");
    holoWaveState.demoTimer = setTimeout(() => {
      setVoiceHudState("idle", "SARA AGENT Voice Ready", "3D Holographic Command Center · Select any message to read aloud, or click Speak.");
    }, 4500);
  });
}

let _bargeInCtx = null;
let _bargeInStream = null;
let _bargeInRaf = null;

function stopBargeInMonitor() {
  if (_bargeInRaf) cancelAnimationFrame(_bargeInRaf);
  _bargeInRaf = null;
  if (_bargeInCtx) _bargeInCtx.close().catch(() => {});
  _bargeInCtx = null;
  if (_bargeInStream) _bargeInStream.getTracks().forEach((t) => t.stop());
  _bargeInStream = null;
}

async function startBargeInMonitor() {
  stopBargeInMonitor();
  if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) return;
  try {
    const stream = await navigator.mediaDevices.getUserMedia({
      audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true },
    });
    if (!state.currentAudio && !window.speechSynthesis?.speaking) {
      stream.getTracks().forEach((t) => t.stop());
      return;
    }
    _bargeInStream = stream;
    const AC = window.AudioContext || window.webkitAudioContext;
    _bargeInCtx = new AC();
    const src = _bargeInCtx.createMediaStreamSource(stream);
    const analyser = _bargeInCtx.createAnalyser();
    analyser.fftSize = 512;
    src.connect(analyser);
    const buf = new Uint8Array(analyser.frequencyBinCount);
    const monitorStartedAt = performance.now();
    let hotFrames = 0;

    const watch = () => {
      if (!state.currentAudio && !window.speechSynthesis?.speaking) {
        stopBargeInMonitor();
        return;
      }
      // Allow browser acoustic echo cancellation ~750ms to adapt when playback begins
      if (performance.now() - monitorStartedAt < 750) {
        hotFrames = 0;
        _bargeInRaf = requestAnimationFrame(watch);
        return;
      }
      analyser.getByteTimeDomainData(buf);
      let peak = 0;
      for (let i = 0; i < buf.length; i++) {
        const v = Math.abs(buf[i] - 128) / 128;
        if (v > peak) peak = v;
      }
      hotFrames = peak > 0.24 ? hotFrames + 1 : 0;
      if (hotFrames >= 5) {
        stopSpeaking(true);
        toast("⚡ Interrupted — Listening", "info");
        if (!state.isListening) setTimeout(toggleVoiceMic, 80);
        return;
      }
      _bargeInRaf = requestAnimationFrame(watch);
    };
    _bargeInRaf = requestAnimationFrame(watch);
  } catch (_) {}
}

function stopSpeaking(wasInterrupted = false) {
  stopBargeInMonitor();
  const hadActiveAudio = Boolean(state.currentAudio || window.speechSynthesis?.speaking);
  if (wasInterrupted || hadActiveAudio) {
    fetch("/api/voice/interrupt", { method: "POST" }).catch(() => {});
  }
  if (state.currentAudio) {
    state.currentAudio.pause();
    state.currentAudio = null;
  }
  if ("speechSynthesis" in window) {
    window.speechSynthesis.cancel();
  }
  $("#stopAudioBtn")?.classList.add("hidden");
  setVoiceHudState("idle", "SARA AGENT Voice Ready", "Say 'Hey SARA' or click Speak to command.");
}

async function speakCharacterVoice(text, onDone) {
  if (!text) return;
  stopSpeaking();
  $("#stopAudioBtn")?.classList.remove("hidden");
  setVoiceHudState("speaking", "Speaking...", "Speak anytime to interrupt (Barge-In Active)");

  const finish = () => {
    stopBargeInMonitor();
    $("#stopAudioBtn")?.classList.add("hidden");
    setVoiceHudState("idle", "SARA AGENT Voice Ready", "Ask a follow-up or say 'Hey SARA'.");
    if (onDone) onDone();
  };

  if (["kokoro", "piper", "sapi"].includes(state.voiceSettings.engine)) {
    try {
      const res = await fetch("/api/voice/speak", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          text,
          engine: state.voiceSettings.engine,
          voice_name: state.voiceSettings.voice_name,
          pitch: Number(state.voiceSettings.pitch),
          rate: Number(state.voiceSettings.rate),
        }),
      });
      if (res.ok) {
        const blob = await res.blob();
        const url = URL.createObjectURL(blob);
        const audio = new Audio(url);
        state.currentAudio = audio;
        audio.onended = () => {
          URL.revokeObjectURL(url);
          state.currentAudio = null;
          finish();
        };
        audio.onerror = () => {
          URL.revokeObjectURL(url);
          state.currentAudio = null;
          finish();
        };
        await audio.play();
        if (state.voiceLoop || state.handsFreeLoop) startBargeInMonitor();
        return;
      }
    } catch (_) {}
  }

  // Fallback to Browser SpeechSynthesis tuned for bold high-pitch tone
  if ("speechSynthesis" in window) {
    const utter = new SpeechSynthesisUtterance(text.replace(/[*_`#]/g, ""));
    const voices = window.speechSynthesis.getVoices();
    const boldVoice = voices.find((v) => /zira|hazel|aria|jenny|kristin|female/i.test(v.name)) || voices[0];
    if (boldVoice) utter.voice = boldVoice;
    utter.pitch = 1.28;
    utter.rate = 1.12;
    utter.onend = finish;
    utter.onerror = finish;
    window.speechSynthesis.speak(utter);
    if (state.voiceLoop || state.handsFreeLoop) startBargeInMonitor();
  } else {
    finish();
  }
}

async function toggleVoiceMic() {
  if (state.isListening && state.mediaRecorder) {
    state.mediaRecorder.stop();
    return;
  }

  if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
    toast("Microphone access unavailable in this browser context.", "error");
    return;
  }

  stopSpeaking();
  let vadCtx = null;
  let vadRaf = null;
  try {
    const stream = await navigator.mediaDevices.getUserMedia({
      audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true },
    });
    state.mediaStream = stream;
    state.audioChunks = [];

    const mimeType = MediaRecorder.isTypeSupported("audio/webm;codecs=opus")
      ? "audio/webm;codecs=opus"
      : (MediaRecorder.isTypeSupported("audio/webm") ? "audio/webm" : "");
    const recorder = mimeType ? new MediaRecorder(stream, { mimeType }) : new MediaRecorder(stream);
    state.mediaRecorder = recorder;

    // Web Audio VAD: live wave level + auto-stop after 1.5s of silence once speech is detected
    let heardSpeech = false;
    let lastVoiceAt = performance.now();
    const startedAt = performance.now();
    try {
      const AC = window.AudioContext || window.webkitAudioContext;
      vadCtx = new AC();
      const src = vadCtx.createMediaStreamSource(stream);
      const analyser = vadCtx.createAnalyser();
      analyser.fftSize = 512;
      src.connect(analyser);
      const buf = new Uint8Array(analyser.frequencyBinCount);

      const monitorVad = () => {
        if (!state.isListening) return;
        analyser.getByteTimeDomainData(buf);
        let peak = 0;
        for (let i = 0; i < buf.length; i++) {
          const v = Math.abs(buf[i] - 128) / 128;
          if (v > peak) peak = v;
        }
        holoWaveState.micLevel = Math.min(1, peak * 3.5);
        const now = performance.now();
        if (peak > 0.032) {
          heardSpeech = true;
          lastVoiceAt = now;
        } else if (heardSpeech && now - lastVoiceAt > 650) {
          if (recorder.state === "recording") recorder.stop();
          return;
        } else if (!heardSpeech && now - startedAt > 4500) {
          if (recorder.state === "recording") recorder.stop();
          return;
        }
        vadRaf = requestAnimationFrame(monitorVad);
      };
      vadRaf = requestAnimationFrame(monitorVad);
    } catch (_) {}

    recorder.ondataavailable = (ev) => {
      if (ev.data && ev.data.size > 0) state.audioChunks.push(ev.data);
    };

    recorder.onstart = () => {
      state.isListening = true;
      fetch("/api/voice/mic-busy", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ active: true }),
      }).catch(() => {});
      $("#voiceMicBtn")?.classList.add("listening");
      if ($("#bar-mic-btn")) {
        $("#bar-mic-btn").setAttribute("aria-pressed", "true");
        $("#bar-mic-btn").classList.add("ring-2", "ring-dark-error", "text-dark-error");
      }
      if ($("#voiceMicLabel")) $("#voiceMicLabel").textContent = "Listening...";
      toast("Listening — speak now", "info");
      setVoiceHudState("listening", "Listening for Command", "Auto-sends after pause or click Pause Listening.");
    };

    recorder.onstop = async () => {
      state.isListening = false;
      holoWaveState.micLevel = 0;
      if (vadRaf) cancelAnimationFrame(vadRaf);
      if (vadCtx) vadCtx.close().catch(() => {});
      $("#voiceMicBtn")?.classList.remove("listening");
      if ($("#bar-mic-btn")) {
        $("#bar-mic-btn").setAttribute("aria-pressed", "false");
        $("#bar-mic-btn").classList.remove("ring-2", "ring-dark-error", "text-dark-error");
      }
      if ($("#voiceMicLabel")) $("#voiceMicLabel").textContent = "Speak";
      if (state.mediaStream) {
        state.mediaStream.getTracks().forEach((t) => t.stop());
        state.mediaStream = null;
      }

      const blob = new Blob(state.audioChunks, { type: recorder.mimeType || "audio/webm" });
      if (blob.size < 400) {
        setVoiceHudState("idle", "SARA AGENT Voice Ready", "No audio captured.");
        return;
      }

      setVoiceHudState("thinking", "Alexa-Core Pipeline...", "Transcribing & routing across agents...");
      try {
        const fd = new FormData();
        fd.append("audio", blob, "voice.webm");
        if (state.activeConversationId) fd.append("conversation_id", String(state.activeConversationId));
        fd.append("speak", state.autoSpeak ? "true" : "false");
        fd.append("language", state.voiceLanguage || $("#voiceLanguageSelect")?.value || "auto");
        const res = await fetch("/api/voice/alexa-turn", { method: "POST", body: fd });
        if (!res.ok) {
          const err = await res.json().catch(() => ({}));
          throw new Error(err.detail || "Voice interaction failed");
        }
        const data = await res.json();
        const transcript = (data.transcript || "").trim();
        if (!transcript) {
          toast("Didn't catch any speech. Try again.");
          setVoiceHudState("idle", "SARA AGENT Voice Ready", "Click Speak to talk.");
          return;
        }
        if (data.detected_language) {
          const badge = $("#hudLangBadge");
          if (badge) badge.textContent = `LANG: ${String(data.detected_language).toUpperCase()}`;
        }
        if (data.ui_action) {
          if (data.ui_action === "voice:listen") {
            switchView("chat");
            if (!state.isListening) setTimeout(toggleVoiceMic, 250);
          } else if (data.ui_action === "voice:stop") {
            if (state.isListening) toggleVoiceMic();
          } else if (data.ui_action.startsWith("view:")) switchView(data.ui_action.slice(5));
          else if (data.ui_action === "new_chat") $("#sidebarNewChatBtn")?.click();
          else if (data.ui_action === "fullscreen") $("#fullscreenBtn")?.click();
          else if (data.ui_action === "phone_screen") $("#toggle-phone-screen-btn")?.click();
        }
        if (data.conversation_id) state.activeConversationId = data.conversation_id;
        appendMessageBubble("user", transcript);
        appendMessageBubble("assistant", data.reply || "Done.", data.tool_events || [], data.model_used || "");
        await Promise.all([loadApprovals(), refreshHealth(), refreshHudCards()]);

        if (data.audio_wav_b64) {
          const bin = atob(data.audio_wav_b64);
          const bytes = new Uint8Array(bin.length);
          for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
          const wavBlob = new Blob([bytes], { type: "audio/wav" });
          const url = URL.createObjectURL(wavBlob);
          const audio = new Audio(url);
          state.currentAudio = audio;
          setVoiceHudState("speaking", "Speaking...", `${data.latency_ms || "--"}ms response (Say anything to interrupt)`);
          $("#stopAudioBtn")?.classList.remove("hidden");
          audio.onended = () => {
            stopBargeInMonitor();
            URL.revokeObjectURL(url);
            state.currentAudio = null;
            $("#stopAudioBtn")?.classList.add("hidden");
            setVoiceHudState("idle", "SARA AGENT Voice Ready", "Ask a follow-up or say 'Hey SARA'.");
            if (state.voiceLoop) toggleVoiceMic();
          };
          await audio.play();
          startBargeInMonitor();
        } else if (state.autoSpeak && data.reply) {
          speakCharacterVoice(data.reply, () => {
            if (state.voiceLoop) toggleVoiceMic();
          });
        } else {
          setVoiceHudState("idle", "SARA AGENT Voice Ready", `Done in ${data.latency_ms || "--"}ms`);
          if (state.voiceLoop) setTimeout(toggleVoiceMic, 250);
        }
      } catch (err) {
        toast(err.message, "error");
        setVoiceHudState("idle", "SARA AGENT Voice Ready", "Voice interaction error.");
      }
    };

    recorder.start();
  } catch (err) {
    toast(`Mic permission error: ${err.message}`, "error");
    setVoiceHudState("idle", "SARA AGENT Voice Ready", "Allow microphone access to use voice.");
  }
}

async function handleVoiceCommand(transcript) {
  if (!transcript) return;
  const lower = transcript.replace(/[.!?]+$/g, "").trim().toLowerCase();

  // Direct UI navigation voice shortcuts
  if (lower.startsWith("open projects") || lower.startsWith("show projects") || lower.startsWith("go to projects")) {
    switchView("projects");
    toast("Opened Projects & Tasks", "success");
    return;
  }
  if (lower.startsWith("open sessions") || lower.startsWith("show sessions") || lower.startsWith("show history")) {
    switchView("sessions");
    toast("Opened Sessions", "success");
    return;
  }
  if (lower.startsWith("open settings") || lower.startsWith("voice settings") || lower.startsWith("go to settings")) {
    switchView("system");
    toast("Opened Settings", "success");
    return;
  }
  if (lower === "new chat" || lower === "new session" || lower === "start new chat") {
    $("#sidebarNewChatBtn")?.click();
    toast("Started new chat", "success");
    return;
  }
  const matchedSec = state.sections.find((s) => lower.includes(`open ${s.name.toLowerCase()}`));
  if (matchedSec) {
    openCustomSection(matchedSec.id);
    if (state.autoSpeak) speakCharacterVoice(`Opening your ${matchedSec.name} section.`);
    return;
  }

  switchView("chat");
  await sendChatMessage(transcript, true);
}

/* ---------------- Navigation & Core Data ---------------- */

const HUB_VIEW_MAP = {
  chat: "command",
  studio: "workspace",
  projects: "workspace",
  devstudio: "workspace",
  pillars: "system",
  memory: "system",
  monitor: "system",
  sessions: "system",
  system: "system",
};

function syncHubNavigation(viewName) {
  const hub = HUB_VIEW_MAP[viewName] || "command";
  $$("#primaryHubNav .hub-pill").forEach((pill) => {
    pill.classList.toggle("active", pill.dataset.hub === hub);
  });
  $$("#mk6SideRail .mk6-side-btn[data-side-view]").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.sideView === viewName && !btn.dataset.focusEl);
  });
  const subBar = $("#subHubBar");
  const subLabel = $("#subHubLabel");
  if (subBar) {
    subBar.classList.toggle("hidden", hub === "command");
    if (subLabel) subLabel.textContent = hub === "workspace" ? "Workspace:" : "Vault & System:";
    $$("#subHubBar .nav-btn[data-hub-group]").forEach((btn) => {
      btn.classList.toggle("hidden", btn.dataset.hubGroup !== hub);
    });
  }
}

function applyUiPrefs() {
  const theme = localStorage.getItem("sara_ui_theme") || "cyan";
  const density = localStorage.getItem("sara_ui_density") || "comfort";
  const zen = localStorage.getItem("sara_ui_zen") === "true";

  document.body.classList.remove("theme-cyan", "theme-stealth", "theme-terminal");
  document.body.classList.add(`theme-${theme}`);
  document.body.classList.toggle("density-compact", density === "compact");
  document.body.classList.toggle("zen-mode", zen);

  if ($("#uiThemeSelect")) $("#uiThemeSelect").value = theme;
  if ($("#uiDensityBtn")) $("#uiDensityBtn").textContent = density === "compact" ? "Density: Compact" : "Density: Comfort";
  $("#zenModeBtn")?.classList.toggle("border-dark-primary", zen);
  $("#zenModeBtn")?.classList.toggle("text-dark-primary", zen);
  if ($("#zenSettingsBtn")) $("#zenSettingsBtn").textContent = zen ? "Zen Focus: ON" : "Zen Focus";
}

function switchView(viewName) {
  // Unknown views (e.g. personal sections in layouts without that panel) must
  // never hide every real view and leave a blank screen.
  if (!$("#view-" + viewName)) viewName = "chat";
  state.activeView = viewName;
  syncHubNavigation(viewName);
  $$(".nav-btn[data-view]").forEach((btn) => btn.classList.toggle("active", btn.dataset.view === viewName));
  if (viewName !== "custom-section") {
    $$("#customSectionsNav .nav-btn").forEach((b) => b.classList.remove("active"));
  }
  $$(".view").forEach((sec) => sec.classList.toggle("active", sec.id === `view-${viewName}`));
  if (viewName === "projects") { loadProjectsAndTasks(); loadLifeFinanceDashboard(); }
  if (viewName === "sessions") loadConversations();
  if (viewName === "system") loadSettings();
  if (viewName === "studio") loadStudioView();
  if (viewName === "memory") loadMemoryMatrixView();
  if (viewName === "monitor") loadMonitorView();
  if (viewName === "devstudio") loadDevStudioView();
  if (viewName === "pillars") loadPillarsView();
}

async function refreshHealth() {
  try {
    const h = await api("/api/health");
    const online = h.ollama?.connected;
    $("#reactorRing").classList.toggle("offline", !online);

    const pending = h.counts.pending_approvals || 0;
    $("#pendingCount").textContent = String(pending);
    $("#pendingBadgeBtn").classList.toggle("hidden", pending === 0);
  } catch (_) {}
}

async function loadProjectFilterOptions() {
  state.projects = await api("/api/projects");
  const select = $("#globalProjectFilter");
  const current = select.value;
  select.innerHTML = `<option value="">All Projects</option>` + state.projects
    .map((p) => `<option value="${p.id}">${escapeHtml(p.name)}</option>`)
    .join("");
  if (current) select.value = current;
}

/* ---------------- Custom Personal Sections ---------------- */

async function loadCustomSections() {
  state.sections = await api("/api/sections");
  const nav = $("#customSectionsNav");
  if (!nav) return;
  nav.innerHTML = state.sections.map((s) => `
    <button class="nav-btn ${state.activeView === "custom-section" && state.activeSectionId === s.id ? "active" : ""}" data-sec-id="${s.id}">
      <span style="color:${escapeHtml(s.color)}">${escapeHtml(s.icon)}</span>
      <span style="flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${escapeHtml(s.name)}</span>
      <span class="muted" style="font-size:11px;">${s.items.length}</span>
    </button>
  `).join("") || `<div class="muted" style="font-size:12px;padding:4px 8px;">No personal sections yet.</div>`;

  nav.querySelectorAll("button[data-sec-id]").forEach((btn) => {
    btn.addEventListener("click", () => openCustomSection(Number(btn.dataset.secId)));
  });

  if (state.activeView === "custom-section" && state.activeSectionId) {
    renderCustomSectionView(state.activeSectionId);
  }
}

function openCustomSection(sectionId) {
  state.activeSectionId = sectionId;
  switchView("custom-section");
  $$("#customSectionsNav .nav-btn").forEach((b) => {
    b.classList.toggle("active", Number(b.dataset.secId) === sectionId);
  });
  renderCustomSectionView(sectionId);
}

function renderCustomSectionView(sectionId) {
  const sec = state.sections.find((s) => s.id === sectionId);
  if (!sec) return;
  if (!$("#customSecIcon") || !$("#customSecTitle") || !$("#sectionItemsList")) return;
  $("#customSecIcon").textContent = sec.icon;
  $("#customSecIcon").style.color = sec.color;
  $("#customSecTitle").textContent = sec.name;
  $("#customSecDesc").textContent = sec.description || `${sec.section_type.toUpperCase()} workspace`;

  const list = $("#sectionItemsList");
  list.innerHTML = sec.items.map((item) => `
    <div class="task-row ${item.is_done ? "done" : ""}">
      <div class="task-left">
        ${sec.section_type === "checklist"
          ? `<input type="checkbox" ${item.is_done ? "checked" : ""} data-sec-toggle="${item.id}" />`
          : `<span>${sec.section_type === "prompts" ? "⚡" : "•"}</span>`}
        <div>
          <div class="task-title">${escapeHtml(item.title)}</div>
          ${item.content ? `<div class="muted" style="font-size:12px;">${escapeHtml(item.content)}</div>` : ""}
        </div>
      </div>
      <div style="display:flex;align-items:center;gap:8px;">
        <span class="badge prio-${escapeHtml(item.priority)}">${escapeHtml(item.priority)}</span>
        ${sec.section_type === "prompts" ? `<button class="mini-btn" data-run-prompt="${item.id}">Run</button>` : ""}
        <button class="mini-btn" data-sec-del="${item.id}">✕</button>
      </div>
    </div>
  `).join("") || `<div class="muted">This section is empty. Add your first item above!</div>`;

  list.querySelectorAll("input[data-sec-toggle]").forEach((cb) => {
    cb.addEventListener("change", async () => {
      await api(`/api/sections/items/${cb.dataset.secToggle}`, {
        method: "PATCH",
        body: JSON.stringify({ is_done: cb.checked }),
      });
      loadCustomSections();
    });
  });

  list.querySelectorAll("button[data-run-prompt]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const item = sec.items.find((i) => i.id === Number(btn.dataset.runPrompt));
      if (item) {
        switchView("chat");
        sendChatMessage(item.content || item.title, true);
      }
    });
  });

  list.querySelectorAll("button[data-sec-del]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      await api(`/api/sections/items/${btn.dataset.secDel}`, { method: "DELETE" });
      loadCustomSections();
    });
  });
}

/* ---------------- Chat & Approvals ---------------- */

let _cachedConversations = [];
let _previewSessionId = null;

async function loadConversations() {
  _cachedConversations = await api("/api/conversations");
  renderSessionsList();
}

function renderSessionsList() {
  const sidebarList = $("#sidebarSessionsList");
  if (sidebarList) {
    const current = _cachedConversations.find((c) => c.id === state.activeConversationId);
    if (current) {
      sidebarList.innerHTML = `
        <button class="conv-item active" data-sidebar-sid="${current.id}" title="${escapeHtml(current.title)}">
          ${escapeHtml(current.title)}
        </button>
      `;
      sidebarList.querySelector("button[data-sidebar-sid]")?.addEventListener("click", () => switchView("chat"));
    } else {
      sidebarList.innerHTML = `<div class="conv-item active" style="cursor:default;">New Session</div>`;
    }
  }

  const list = $("#sessionsManagerList");
  if (!list) return;
  const query = ($("#sessionSearchInput")?.value || "").trim().toLowerCase();
  const filtered = _cachedConversations.filter((c) => !query || c.title.toLowerCase().includes(query));

  list.innerHTML = filtered.map((c) => `
    <div class="session-card ${c.id === (_previewSessionId || state.activeConversationId) ? "active" : ""}" data-sid="${c.id}">
      <div class="project-top">
        <strong style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${escapeHtml(c.title)}</strong>
        <button class="mini-btn" data-del-session="${c.id}" title="Delete session">✕</button>
      </div>
      <div class="muted" style="font-size:11.5px;">
        ${c.project_name ? `${escapeHtml(c.project_name)} · ` : ""}${c.message_count ?? 0} msgs · ${escapeHtml((c.updated_at || "").slice(0, 10))}
      </div>
    </div>
  `).join("") || `<div class="muted">No sessions found.</div>`;

  list.querySelectorAll(".session-card").forEach((card) => {
    card.addEventListener("click", (e) => {
      if (e.target.closest("button[data-del-session]")) return;
      previewSession(Number(card.dataset.sid));
    });
  });

  list.querySelectorAll("button[data-del-session]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const sid = Number(btn.dataset.delSession);
      await api(`/api/conversations/${sid}`, { method: "DELETE" });
      if (state.activeConversationId === sid) state.activeConversationId = null;
      if (_previewSessionId === sid) {
        _previewSessionId = null;
        $("#sessionPreviewTitle").textContent = "Select a Session";
        $("#sessionPreviewMessages").innerHTML = `<span class="muted">Session deleted.</span>`;
        $("#resumeSessionBtn").classList.add("hidden");
      }
      toast("Session deleted");
      loadConversations();
    });
  });
}

async function previewSession(convId) {
  _previewSessionId = convId;
  renderSessionsList();
  const conv = _cachedConversations.find((c) => c.id === convId);
  $("#sessionPreviewTitle").textContent = conv ? conv.title : `Session #${convId}`;
  $("#resumeSessionBtn").classList.remove("hidden");
  $("#resumeSessionBtn").onclick = () => openConversation(convId);

  const msgs = await api(`/api/conversations/${convId}/messages`);
  const box = $("#sessionPreviewMessages");
  box.innerHTML = msgs.map((m) => `
    <div class="msg-bubble ${m.role === "user" ? "msg-user" : "msg-assistant"}" style="max-width:92%;">
      <div>${escapeHtml(m.content)}</div>
      <div class="msg-meta"><span>${escapeHtml(m.role)}</span><span>${escapeHtml((m.created_at || "").replace("T", " ").slice(0, 19))}</span></div>
    </div>
  `).join("") || `<div class="muted">Empty session.</div>`;
}

async function openConversation(convId) {
  state.activeConversationId = convId;
  await loadConversations();
  const msgs = await api(`/api/conversations/${convId}/messages`);
  const container = $("#chatMessages");
  container.innerHTML = "";
  msgs.forEach((m) => appendMessageBubble(m.role, m.content, m.tool_calls || [], m.model_used));
  switchView("chat");
}

function appendMessageBubble(role, content, toolEvents = [], modelUsed = "") {
  const container = $("#chatMessages");
  const wrapper = document.createElement("div");
  wrapper.className = role === "user" ? "flex flex-col items-end gap-1" : "flex flex-col items-start gap-1";

  const bubble = document.createElement("div");
  bubble.className = role === "user"
    ? "max-w-[85%] rounded-md bg-dark-primary-container text-dark-on-primary-container px-4 py-2.5 whitespace-pre-wrap text-body-md"
    : "max-w-[92%] rounded-md bg-dark-surface-container border border-dark-outline-variant text-dark-on-surface px-4 py-3 text-body-md space-y-1";
  if (role === "assistant" && window.marked?.parse) {
    bubble.innerHTML = window.marked.parse(escapeHtml(content));
  } else {
    bubble.textContent = content;
  }

  if (role === "assistant") {
    const meta = document.createElement("div");
    meta.className = "mt-2 flex flex-wrap items-center gap-2 text-xs text-dark-on-surface-variant";
    if (modelUsed) meta.innerHTML += `<span class="font-mono">${escapeHtml(modelUsed)}</span>`;
    toolEvents.forEach((ev) => {
      meta.innerHTML += `<span class="px-2 py-0.5 rounded-full bg-dark-surface-container-lowest border border-dark-outline-variant font-mono text-dark-primary">${escapeHtml(ev.tool_name)}</span>`;
    });
    const replayBtn = document.createElement("button");
    replayBtn.type = "button";
    replayBtn.className = "px-2 py-0.5 rounded bg-dark-surface-container-high border border-dark-outline-variant text-xs text-dark-primary hover:border-dark-primary";
    replayBtn.textContent = "🔊 Speak";
    replayBtn.onclick = () => speakCharacterVoice(content);
    meta.appendChild(replayBtn);

    const copyBtn = document.createElement("button");
    copyBtn.type = "button";
    copyBtn.className = "px-2 py-0.5 rounded bg-dark-surface-container-high border border-dark-outline-variant text-xs text-dark-on-surface-variant hover:text-dark-on-surface";
    copyBtn.textContent = "📋 Copy";
    copyBtn.onclick = () => {
      navigator.clipboard?.writeText(content || "").then(() => toast("Copied reply", "success")).catch(() => {});
    };
    meta.appendChild(copyBtn);
    bubble.appendChild(meta);
  } else {
    const uMeta = document.createElement("div");
    uMeta.className = "mt-1 flex justify-end";
    const copyBtn = document.createElement("button");
    copyBtn.type = "button";
    copyBtn.className = "text-[10px] opacity-75 hover:opacity-100 underline";
    copyBtn.textContent = "Copy";
    copyBtn.onclick = () => {
      navigator.clipboard?.writeText(content || "").then(() => toast("Copied prompt", "success")).catch(() => {});
    };
    uMeta.appendChild(copyBtn);
    bubble.appendChild(uMeta);
  }
  wrapper.appendChild(bubble);
  container.appendChild(wrapper);
  container.scrollTop = container.scrollHeight;
}

async function loadApprovals() {
  const approvals = await api("/api/approvals?status=pending");
  const bar = $("#inlineApprovalsBar");
  if (!approvals.length) {
    bar.classList.add("hidden");
    bar.innerHTML = "";
    return;
  }
  bar.classList.remove("hidden");
  bar.innerHTML = (approvals.length ? `
    <div class="flex items-center justify-between text-xs pb-1">
      <span class="font-mono text-dark-tertiary uppercase tracking-wider">Pending Approvals (${approvals.length})</span>
      <button id="clearAllApprovalsBtn" type="button" class="px-2.5 py-0.5 rounded bg-dark-surface-container-high border border-dark-outline-variant text-[11px] hover:border-dark-primary">Clear All</button>
    </div>
  ` : "") + approvals.map((a) => `
    <div class="approval-card">
      <div><strong>Approval Required:</strong> ${escapeHtml(a.summary)}</div>
      <div class="approval-actions">
        <button class="btn-approve" data-act="approve" data-id="${a.id}">Approve</button>
        <button class="btn-reject" data-act="reject" data-id="${a.id}">Reject</button>
      </div>
    </div>
  `).join("");

  $("#clearAllApprovalsBtn")?.addEventListener("click", async () => {
    const r = await api("/api/approvals/clear", { method: "POST", body: "{}" });
    toast(`Cleared ${r.cleared || 0} pending approval(s)`, "info");
    await Promise.all([loadApprovals(), refreshHealth(), loadProjectsAndTasks()]);
  });

  bar.querySelectorAll("button[data-act]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      await api(`/api/approvals/${btn.dataset.id}/${btn.dataset.act}`, { method: "POST", body: "{}" });
      toast(`Action ${btn.dataset.act}d`);
      await Promise.all([loadApprovals(), refreshHealth(), loadProjectsAndTasks()]);
    });
  });
}

async function sendChatMessage(text, fromVoice = false) {
  const trimmed = text.trim();
  if (!trimmed) return;
  const lowerCmd = trimmed.toLowerCase().replace(/[.!?]+$/g, "").trim();
  if (["voice", "voice mode", "start voice", "open voice", "voice listen", "voice listening"].includes(lowerCmd)) {
    switchView("chat");
    appendMessageBubble("user", trimmed);
    appendMessageBubble("assistant", "Voice listening active, Boss. Speak now.");
    $("#chatInput").value = "";
    if (!state.isListening) setTimeout(toggleVoiceMic, 120);
    return;
  }
  if (["stop voice", "voice stop", "pause voice"].includes(lowerCmd)) {
    appendMessageBubble("user", trimmed);
    appendMessageBubble("assistant", "Voice listening paused.");
    $("#chatInput").value = "";
    if (state.isListening) toggleVoiceMic();
    return;
  }
  appendMessageBubble("user", trimmed);
  $("#chatInput").value = "";
  $("#sendChatBtn").disabled = true;
  setVoiceHudState("thinking", "Processing...", "SARA AGENT is responding...");

  const container = $("#chatMessages");
  const liveWrapper = document.createElement("div");
  liveWrapper.className = "flex flex-col items-start gap-1";
  const liveBubble = document.createElement("div");
  liveBubble.className = "max-w-[92%] rounded-md bg-dark-surface-container border border-dark-outline-variant text-dark-on-surface px-4 py-3 whitespace-pre-wrap text-body-md";
  const textEl = document.createElement("div");
  textEl.textContent = "Thinking...";
  liveBubble.appendChild(textEl);
  liveWrapper.appendChild(liveBubble);
  container.appendChild(liveWrapper);
  container.scrollTop = container.scrollHeight;

  let fullReply = "";
  let metaInfo = {};
  let spokenCursor = 0;
  const ttsQueue = [];
  let ttsPlaying = false;

  const pumpTtsQueue = async () => {
    if (ttsPlaying || !ttsQueue.length) return;
    ttsPlaying = true;
    while (ttsQueue.length && state.autoSpeak) {
      const chunk = ttsQueue.shift();
      await new Promise((resolve) => {
        speakCharacterVoice(chunk, resolve);
      });
    }
    ttsPlaying = false;
  };

  try {
    const reqBody = {
      message: trimmed,
      conversation_id: state.activeConversationId,
      project_id: state.activeProjectId,
    };
    if (state.modelOverride) reqBody.model = state.modelOverride;

    const res = await fetch("/api/chat/stream", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(reqBody),
    });
    if (!res.ok || !res.body) throw new Error("Chat request failed");

    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    let started = false;

    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const lines = buffer.split("\n\n");
      buffer = lines.pop() || "";
      for (const block of lines) {
        if (!block.startsWith("data: ")) continue;
        const ev = JSON.parse(block.slice(6));
        if (ev.type === "meta") {
          metaInfo = ev;
          state.activeConversationId = ev.conversation_id;
        } else if (ev.type === "token") {
          if (!started) {
            textEl.textContent = "";
            started = true;
          }
          fullReply += ev.text;
          textEl.textContent = fullReply;
          container.scrollTop = container.scrollHeight;
          if (state.autoSpeak) {
            const pending = fullReply.slice(spokenCursor);
            const m = pending.match(/^([\s\S]+?[.!?])(?:\s|$)/);
            if (m && m[1].trim().length >= 8) {
              spokenCursor += m[1].length;
              ttsQueue.push(m[1].trim());
              pumpTtsQueue();
            }
          }
        } else if (ev.type === "done") {
          fullReply = ev.reply || fullReply;
          textEl.textContent = fullReply;
        }
      }
    }

    const meta = document.createElement("div");
    meta.className = "msg-meta";
    if (metaInfo.model_used) meta.innerHTML += `<span><code>${escapeHtml(metaInfo.model_used)}</code></span>`;
    (metaInfo.tool_events || []).forEach((t) => {
      meta.innerHTML += `<span class="tool-pill">${escapeHtml(t.tool_name)}</span>`;
      const undoInfo = t?.output?.undo;
      if (undoInfo && undoInfo.kind && undoInfo.target) {
        const undoBtn = document.createElement("button");
        undoBtn.type = "button";
        undoBtn.className = "mini-btn";
        undoBtn.textContent = "Undo";
        undoBtn.onclick = async () => {
          await api("/api/pro/undo", { method: "POST", body: JSON.stringify(undoInfo) });
          undoBtn.disabled = true;
          undoBtn.textContent = "Undone";
          toast("Action undone", "info");
          await Promise.all([refreshHealth(), refreshHudCards(), loadProjectsAndTasks()]);
        };
        meta.appendChild(undoBtn);
      }
    });
    const replayBtn = document.createElement("button");
    replayBtn.type = "button";
    replayBtn.className = "mini-btn";
    replayBtn.textContent = "Speak";
    replayBtn.onclick = () => speakCharacterVoice(fullReply);
    meta.appendChild(replayBtn);
    const copyBtn = document.createElement("button");
    copyBtn.type = "button";
    copyBtn.className = "mini-btn";
    copyBtn.textContent = "Copy";
    copyBtn.onclick = () => {
      navigator.clipboard?.writeText(fullReply || "").then(() => toast("Copied reply", "success")).catch(() => {});
    };
    meta.appendChild(copyBtn);
    liveBubble.appendChild(meta);

    await Promise.all([loadConversations(), loadApprovals(), refreshHealth(), refreshHudCards()]);

    if (state.autoSpeak) {
      const tail = fullReply.slice(spokenCursor).trim();
      if (tail) ttsQueue.push(tail);
      await pumpTtsQueue();
      if (state.handsFreeLoop && !state.isListening) toggleVoiceMic();
    } else {
      setVoiceHudState("idle", "Voice Standby", "Select text to read aloud, or click Speak.");
      if (state.handsFreeLoop && !state.isListening) toggleVoiceMic();
    }
  } catch (err) {
    liveBubble.remove();
    toast(err.message);
    setVoiceHudState("idle", "SARA AGENT Voice Ready", "Error occurred.");
  } finally {
    $("#sendChatBtn").disabled = false;
  }
}

/* ---------------- Projects & Tasks ---------------- */

async function loadProjectsAndTasks() {
  loadPlaneHub();
  await loadProjectFilterOptions();
  const baseParams = new URLSearchParams();
  if (state.activeProjectId) baseParams.set("project_id", String(state.activeProjectId));
  const allTasks = await api(`/api/tasks?${baseParams.toString()}`);

  const completedCount = allTasks.filter((t) => t.status === "done").length;
  const issueCount = allTasks.filter((t) => t.status === "blocked").length;
  const incompleteCount = allTasks.length - completedCount;

  const summaryBar = $("#tasksSummaryBar");
  if (summaryBar) {
    summaryBar.innerHTML = `
      <span class="summary-pill">Total<strong>${allTasks.length}</strong></span>
      <span class="summary-pill done">Completed<strong>${completedCount}</strong></span>
      <span class="summary-pill">Incomplete<strong>${incompleteCount}</strong></span>
      <span class="summary-pill issue">Issues / Blocked<strong>${issueCount}</strong></span>
    `;
  }

  state.tasks = state.taskStatusFilter
    ? allTasks.filter((t) => t.status === state.taskStatusFilter)
    : allTasks;

  $("#projectsGrid").innerHTML = state.projects.map((p) => `
    <div class="project-card">
      <div class="project-top">
        <strong><span class="project-dot" style="background:${escapeHtml(p.color)}"></span>${escapeHtml(p.name)}</strong>
        <span class="badge prio-${escapeHtml(p.priority)}">${escapeHtml(p.priority)}</span>
      </div>
      <div class="muted">${escapeHtml(p.description || p.goals || "No description")}</div>
      <div class="progress-track"><div class="progress-fill" style="width:${p.progress_pct}%"></div></div>
      <div class="project-top" style="font-size:12px;">
        <span class="muted">${p.done_tasks}/${p.total_tasks} tasks (${p.progress_pct}%)</span>
        <button class="mini-btn" data-focus="${p.id}">Focus</button>
      </div>
    </div>
  `).join("");

  $$("#projectsGrid button[data-focus]").forEach((b) => {
    b.addEventListener("click", () => {
      state.activeProjectId = Number(b.dataset.focus);
      $("#globalProjectFilter").value = String(state.activeProjectId);
      loadProjectsAndTasks();
    });
  });

  $("#tasksList").innerHTML = state.tasks.map((t) => `
    <div class="task-row ${t.status === "done" ? "done" : ""}">
      <div class="task-left">
        <input type="checkbox" ${t.status === "done" ? "checked" : ""} data-toggle="${t.id}" />
        <div>
          <div class="task-title"><strong>#${t.id}</strong> ${escapeHtml(t.title)}</div>
          <div class="muted" style="font-size:12px;">${escapeHtml(t.project_name || "Personal")} · ${t.estimated_mins}m</div>
        </div>
      </div>
      <div style="display:flex;align-items:center;gap:8px;">
        <span class="badge prio-${escapeHtml(t.priority)}">${escapeHtml(t.priority)}</span>
        <select class="input-select" style="padding:3px 6px;font-size:11.5px;" data-status-sel="${t.id}">
          <option value="todo" ${t.status === "todo" ? "selected" : ""}>Todo</option>
          <option value="in_progress" ${t.status === "in_progress" ? "selected" : ""}>In Progress</option>
          <option value="blocked" ${t.status === "blocked" ? "selected" : ""}>Issue / Blocked</option>
          <option value="done" ${t.status === "done" ? "selected" : ""}>Completed</option>
        </select>
        <button class="mini-btn" data-del-task="${t.id}">✕</button>
      </div>
    </div>
  `).join("") || `<div class="muted">No tasks found.</div>`;

  $$("#tasksList input[data-toggle]").forEach((cb) => {
    cb.addEventListener("change", async () => {
      const next = cb.checked ? "done" : "todo";
      await api(`/api/tasks/${cb.dataset.toggle}`, {
        method: "PATCH",
        body: JSON.stringify({ status: next }),
      });
      toast(next === "done" ? "Task marked completed" : "Task reopened", "success");
      loadProjectsAndTasks();
      refreshHealth();
    });
  });

  $$("#tasksList select[data-status-sel]").forEach((sel) => {
    sel.addEventListener("change", async () => {
      await api(`/api/tasks/${sel.dataset.statusSel}`, {
        method: "PATCH",
        body: JSON.stringify({ status: sel.value }),
      });
      toast(`Task status: ${sel.value.replace("_", " ")}`, sel.value === "blocked" ? "error" : "success");
      loadProjectsAndTasks();
      refreshHealth();
    });
  });

  $$("#tasksList button[data-del-task]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      await api(`/api/tasks/${btn.dataset.delTask}`, { method: "DELETE" });
      toast("Task deleted");
      loadProjectsAndTasks();
      refreshHealth();
    });
  });
}

/* ---------------- Settings (Voice + Ollama) ---------------- */

async function loadSettings() {
  const [sysData, voiceData, healthData] = await Promise.all([
    api("/api/settings"),
    api("/api/voice/voices"),
    api("/api/health"),
  ]);
  const s = sysData.settings;
  $("#settingOllamaUrl").value = s.ollama_base_url || "http://localhost:11434";
  $("#settingOllamaModel").value = s.ollama_model || "qwen2.5:7b";
  $("#settingEmbedModel").value = s.ollama_embed_model || "nomic-embed-text";
  $("#settingNumCtx").value = s.ollama_num_ctx || "4096";
  $("#settingKeepAlive").value = s.ollama_keep_alive || "30m";
  $("#settingPersona").value = s.persona_prompt || "";
  $("#settingWorkspaceRoot").value = s.workspace_root || "";

  state.autoSpeak = (s.voice_auto_speak ?? "false") === "true";
  $("#settingAutoSpeak").checked = state.autoSpeak;
  $("#autoSpeakBtn").classList.toggle("active", state.autoSpeak);
  $("#autoSpeakBtn").textContent = state.autoSpeak ? "Auto-Read ON" : "Manual Read";

  state.voiceLanguage = s.voice_language || "auto";
  if ($("#voiceLanguageSelect")) $("#voiceLanguageSelect").value = state.voiceLanguage;
  if ($("#hudLangBadge")) $("#hudLangBadge").textContent = `LANG: ${String(state.voiceLanguage).toUpperCase()}`;
  if ($("#permissionLevel2Select")) $("#permissionLevel2Select").value = s.permission_level2_mode || "auto";

  state.voiceSettings = {
    engine: s.voice_engine || "piper",
    voice_name: s.voice_name || "en_US-kristin-medium",
    pitch: Number(s.voice_pitch ?? 5),
    rate: Number(s.voice_rate ?? 2),
  };

  $("#settingVoiceEngine").value = state.voiceSettings.engine;
  $("#settingVoicePitch").value = String(state.voiceSettings.pitch);
  $("#settingVoiceRate").value = String(state.voiceSettings.rate);
  $("#pitchValLabel").textContent = String(state.voiceSettings.pitch);
  $("#rateValLabel").textContent = String(state.voiceSettings.rate);
  if ($("#activeVoicePill")) {
    $("#activeVoicePill").textContent = `${String(state.voiceSettings.engine).toUpperCase()} · ${state.voiceSettings.voice_name}`;
  }

  state.allVoices = voiceData.voices || [];
  populateVoiceSelectForEngine(state.voiceSettings.engine, state.voiceSettings.voice_name);

  $("#recommendedModelsList").innerHTML = sysData.recommended_models.map((m) => `
    <button type="button" class="chip-btn" data-use-model="${escapeHtml(m.name)}">${escapeHtml(m.name)} (${escapeHtml(m.size)})</button>
  `).join("");
  $$("#recommendedModelsList button[data-use-model]").forEach((b) => {
    b.addEventListener("click", () => { $("#settingOllamaModel").value = b.dataset.useModel; });
  });

  const installed = sysData.ollama?.models || [];
  $("#installedModelsList").innerHTML = sysData.ollama?.connected
    ? (installed.map((m) => `<span class="tool-pill">${escapeHtml(m.name)} (${m.size_gb} GB)</span>`).join(" ") || "Ollama connected, no models pulled.")
    : `Offline (${escapeHtml(sysData.ollama?.base_url || "")})`;

  const sys = healthData.system || {};
  const cnt = healthData.counts || {};
  $("#systemSpecsBody").innerHTML = `
    <div class="spec-row"><span>CPU Usage</span><strong>${sys.cpu_percent ?? "--"}%</strong></div>
    <div class="spec-row"><span>Memory</span><strong>${sys.memory_used_gb ?? "--"} / ${sys.memory_total_gb ?? "--"} GB (${sys.memory_percent ?? "--"}%)</strong></div>
    <div class="spec-row"><span>Disk Free</span><strong>${sys.disk_free_gb ?? "--"} GB</strong></div>
    <div class="spec-row"><span>Active Projects</span><strong>${cnt.projects ?? 0}</strong></div>
    <div class="spec-row"><span>Open Tasks</span><strong>${cnt.open_tasks ?? 0}</strong></div>
    <div class="spec-row"><span>Stored Memories</span><strong>${cnt.memories ?? 0}</strong></div>
  `;

  await Promise.all([loadGoogleAndReminders(), loadPhoneBridge(), loadWakeStatus(), loadPlaneHub(), loadStorageAndBackups(), loadVoiceCatalog()]);
}

let _voiceCatalogData = null;
let _voiceCatFilter = "all";

function populateVoiceSelectForEngine(engine, preferredName = "") {
  const voiceSelect = $("#settingVoiceName");
  if (!voiceSelect) return;
  const all = state.allVoices || [];
  const filtered = engine === "browser" ? all : all.filter((v) => v.engine === engine);
  const list = filtered.length ? filtered : (all.length ? all : [{ name: "en_US-kristin-medium", gender: "Female", engine: "piper" }]);
  voiceSelect.innerHTML = list
    .map((v) => `<option value="${escapeHtml(v.name)}">${escapeHtml(v.name)} (${escapeHtml(v.gender)})</option>`)
    .join("");
  if (preferredName && list.some((v) => v.name === preferredName)) {
    voiceSelect.value = preferredName;
  } else if (list[0]) {
    voiceSelect.value = list[0].name;
  }
}

async function loadVoiceCatalog() {
  const grid = $("#voiceCatalogGrid");
  if (!grid) return;
  try {
    const cat = await api("/api/voice/catalog");
    _voiceCatalogData = cat;
    renderVoiceCatalog(_voiceCatFilter);
  } catch (err) {
    grid.innerHTML = `<div class="sm:col-span-2 text-dark-error">${escapeHtml(err.message)}</div>`;
  }
}

function renderVoiceCatalog(filter = "all") {
  _voiceCatFilter = filter || "all";
  const grid = $("#voiceCatalogGrid");
  const cat = _voiceCatalogData;
  if (!grid || !cat) return;

  const cards = [];
  if (filter === "all" || filter === "kokoro") {
    for (const m of (cat.kokoro_models || [])) {
      cards.push(`
        <div class="p-2.5 rounded bg-dark-surface-container-lowest border ${m.active ? "border-success" : "border-dark-outline-variant"} flex items-center justify-between gap-2">
          <div class="min-w-0">
            <div class="font-bold text-dark-on-surface truncate">${escapeHtml(m.id)} <span class="font-mono text-[10px] text-dark-primary">${escapeHtml(m.language)}</span></div>
            <div class="text-[10px] text-dark-on-surface-variant truncate">${escapeHtml(m.gender)}</div>
          </div>
          <button type="button" class="vcat-switch-btn shrink-0 px-2.5 py-1 rounded ${m.active ? "bg-success text-on-success" : "bg-dark-primary-container text-dark-on-primary-container"} font-bold text-[10px]" data-v-engine="kokoro" data-v-name="${escapeHtml(m.id)}">${m.active ? "Active ✓" : "Switch & Play"}</button>
        </div>
      `);
    }
  }
  if (filter === "all" || filter === "piper") {
    for (const p of (cat.piper_models || [])) {
      const actionBtn = p.installed
        ? `<button type="button" class="vcat-switch-btn shrink-0 px-2.5 py-1 rounded ${p.active ? "bg-success text-on-success" : "bg-dark-primary-container text-dark-on-primary-container"} font-bold text-[10px]" data-v-engine="piper" data-v-name="${escapeHtml(p.id)}">${p.active ? "Active ✓" : "Switch & Play"}</button>`
        : `<button type="button" class="vcat-install-btn shrink-0 px-2.5 py-1 rounded bg-dark-surface-container-high border border-dark-primary text-dark-primary font-bold text-[10px]" data-v-install="${escapeHtml(p.id)}">Download (${p.size_mb}M)</button>`;
      cards.push(`
        <div class="p-2.5 rounded bg-dark-surface-container-lowest border ${p.active ? "border-success" : "border-dark-outline-variant"} flex items-center justify-between gap-2">
          <div class="min-w-0">
            <div class="font-bold text-dark-on-surface truncate">${escapeHtml(p.id)} <span class="font-mono text-[10px] text-success">${p.installed ? `${p.size_mb} MB` : "NOT INSTALLED"}</span></div>
            <div class="text-[10px] text-dark-on-surface-variant truncate">${escapeHtml(p.label)} · ${escapeHtml(p.language)}</div>
          </div>
          ${actionBtn}
        </div>
      `);
    }
  }
  if (filter === "stt") {
    for (const s of (cat.stt_models || [])) {
      cards.push(`
        <div class="p-2.5 rounded bg-dark-surface-container-lowest border border-dark-outline-variant flex items-center justify-between gap-2">
          <div class="min-w-0">
            <div class="font-bold text-dark-on-surface">${escapeHtml(s.id)}</div>
            <div class="text-[10px] text-dark-on-surface-variant">${escapeHtml(s.label)}</div>
          </div>
          <span class="px-2 py-0.5 rounded bg-success/20 text-success font-mono text-[10px] font-bold">READY</span>
        </div>
      `);
    }
  }
  grid.innerHTML = cards.join("") || `<div class="sm:col-span-2 text-dark-on-surface-variant">No voice models in this category.</div>`;

  $$(".vcat-switch-btn").forEach((btn) => {
    btn.addEventListener("click", async () => {
      await switchVoiceModelUi(btn.dataset.vEngine, btn.dataset.vName, true);
    });
  });
  $$(".vcat-install-btn").forEach((btn) => {
    btn.addEventListener("click", async () => {
      btn.textContent = "Installing...";
      try {
        await api("/api/voice/install", { method: "POST", body: JSON.stringify({ model_id: btn.dataset.vInstall }) });
        toast(`Installed ${btn.dataset.vInstall}`, "success");
        await loadSettings();
      } catch (err) {
        toast(`Install failed: ${err.message}`, "error");
        loadVoiceCatalog();
      }
    });
  });
}

async function switchVoiceModelUi(engine, voiceName, previewSpeech = true) {
  try {
    const res = await api("/api/voice/switch", {
      method: "POST",
      body: JSON.stringify({
        engine,
        voice_name: voiceName,
        pitch: Number($("#settingVoicePitch")?.value ?? state.voiceSettings.pitch),
        rate: Number($("#settingVoiceRate")?.value ?? state.voiceSettings.rate),
      }),
    });
    state.voiceSettings = {
      engine: res.engine,
      voice_name: res.voice_name,
      pitch: Number(res.pitch),
      rate: Number(res.rate),
    };
    if ($("#settingVoiceEngine")) $("#settingVoiceEngine").value = res.engine;
    populateVoiceSelectForEngine(res.engine, res.voice_name);
    if ($("#activeVoicePill")) $("#activeVoicePill").textContent = `${res.engine.toUpperCase()} · ${res.voice_name}`;
    toast(`Switched voice to ${res.voice_name} (${res.engine})`, "success");
    if (previewSpeech) {
      speakCharacterVoice(
        res.voice_name.startsWith("ta_")
          ? "வணக்கம் பாஸ்! தமிழ் குரல் இப்போது தயாராக உள்ளது."
          : `Voice model switched to ${res.voice_name.replace(/[_-]/g, " ")}, Boss.`
      );
    }
    loadVoiceCatalog();
  } catch (err) {
    toast(`Voice switch failed: ${err.message}`, "error");
  }
}

async function loadWakeStatus() {
  try {
    const [w, agentsData] = await Promise.all([
      api("/api/voice/wake-status"),
      api("/api/agents/status").catch(() => null),
    ]);
    const el = $("#wakeStatusText");
    const btn = $("#wakeToggleBtn");
    const wordsInput = $("#wakeWordsInput");
    if (el) el.textContent = w.running
      ? `ALWAYS-ON MIC (${w.wake_word || "Hey SARA"} · Thr ${w.threshold})`
      : "ECO ON-DEMAND (Mic Off · Use Alt+Space / Ctrl+M / 'voice')";
    if (btn) {
      btn.dataset.enabled = String(Boolean(w.running));
      btn.textContent = w.running ? "🎙 Always-On Mic: ON" : "🎙 Eco-Mic (On-Demand)";
    }
    if (wordsInput && Array.isArray(w.wake_words) && w.wake_words.length) {
      wordsInput.value = w.wake_words.join(", ");
    }
    const agentsBtn = $("#hudAgentsBtn");
    if (agentsBtn && agentsData && Array.isArray(agentsData.agents)) {
      const activeCount = agentsData.agents.filter((a) => a.status === "online" || a.status === "armed").length;
      agentsBtn.textContent = `${activeCount}/${agentsData.agents.length} ONLINE ↻`;
    }
  } catch (_) {}
}

async function loadPhoneBridge() {
  const [pStatus, msgs, dig] = await Promise.all([
    api("/api/phone/status"),
    api("/api/phone/messages?limit=12"),
    api("/api/phone/digest").catch(() => null),
  ]);

  if ($("#phoneSmartDigestBox") && dig) {
    $("#phoneSmartDigestBox").textContent = `SMART DIGEST: ${dig.summary} (${dig.total_scanned} scanned)`;
  }

  renderPhoneDeviceDemo(pStatus.phone_device || {});

  const box = $("#phoneStatusBox");
  if (box) {
    box.innerHTML = `
      <div class="spec-row"><span>Webhook URL</span><code class="mono">${escapeHtml(pStatus.webhook_url)}</code></div>
      <div class="spec-row"><span>Outbound Poller</span><code class="mono">${escapeHtml(pStatus.outbound_url)}</code></div>
      <div class="spec-row"><span>Header <code>X-Sara-Phone-Token</code></span><code class="mono">${escapeHtml(pStatus.pairing_token)}</code></div>
      <div class="spec-row"><span>Synced Messages</span><strong>${pStatus.total_messages}</strong></div>
    `;
  }
  if ($("#phoneNtfyInput") && pStatus.ntfy_url !== undefined) {
    $("#phoneNtfyInput").value = pStatus.ntfy_url;
  }

  const list = $("#phoneMessagesList");
  if (list) {
    list.innerHTML = msgs.map((m) => `
      <div class="spec-row" style="flex-direction:column;gap:2px;">
        <div>
          <span class="badge">${escapeHtml(m.channel)} · ${escapeHtml(m.direction)}</span>
          <strong>${escapeHtml(m.sender || m.title || m.phone_number || "Phone")}</strong>
        </div>
        <div>${escapeHtml(m.body)}</div>
      </div>
    `).join("") || `<div class="muted">No phone messages synced yet.</div>`;
  }
}

async function loadGoogleAndReminders() {
  const [gStatus, reminders] = await Promise.all([
    api("/api/google/status"),
    api("/api/reminders"),
  ]);

  const statusBox = $("#googleStatusBox");
  if (statusBox) {
    statusBox.innerHTML = gStatus.connected
      ? `<span class="tool-pill">Connected: ${escapeHtml(gStatus.email || "Google Account")}</span>`
      : gStatus.credentials_present
        ? `Credentials uploaded. Click <strong>Connect Google Account</strong> to authorize Gmail & Calendar.`
        : `Not connected. Upload your Google OAuth Desktop <code>credentials.json</code> to enable Gmail & Calendar sync.`;
  }

  if (gStatus.connected) {
    const emailData = await api("/api/google/emails?limit=5");
    $("#googleEmailsList").innerHTML = (emailData.emails || []).map((em) => `
      <div class="spec-row" style="flex-direction:column;gap:2px;">
        <strong>${escapeHtml(em.subject)}</strong>
        <span class="muted" style="font-size:11.5px;">${escapeHtml(em.from)}</span>
      </div>
    `).join("") || `<div class="muted">Inbox empty.</div>`;
  }

  const remList = $("#remindersList");
  if (remList) {
    remList.innerHTML = reminders.map((r) => `
      <div class="spec-row" style="align-items:center;">
        <div>
          <strong style="${r.status === "done" ? "text-decoration:line-through;opacity:0.6;" : ""}">${escapeHtml(r.title)}</strong>
          <div class="muted" style="font-size:11.5px;">${escapeHtml(r.remind_at.replace("T", " ").slice(0, 16))}${r.google_event_id ? " · Google Synced" : ""}</div>
        </div>
        <div style="display:flex;gap:6px;">
          ${r.status === "pending" ? `<button class="mini-btn" data-rem-done="${r.id}">✓</button>` : ""}
          <button class="mini-btn" data-rem-del="${r.id}">✕</button>
        </div>
      </div>
    `).join("") || `<div class="muted">No reminders set.</div>`;

    remList.querySelectorAll("button[data-rem-done]").forEach((b) => {
      b.addEventListener("click", async () => {
        await api(`/api/reminders/${b.dataset.remDone}`, { method: "PATCH", body: JSON.stringify({ status: "done" }) });
        loadGoogleAndReminders();
      });
    });
    remList.querySelectorAll("button[data-rem-del]").forEach((b) => {
      b.addEventListener("click", async () => {
        await api(`/api/reminders/${b.dataset.remDel}`, { method: "DELETE" });
        loadGoogleAndReminders();
      });
    });
  }
}

/* ---------------- Modals & Events ---------------- */

function openModal(title, bodyHtml) {
  $("#modalTitle").textContent = title;
  $("#modalBody").innerHTML = bodyHtml;
  $("#modalOverlay").classList.remove("hidden");
}

function closeModal() { $("#modalOverlay").classList.add("hidden"); }

function setupModals() {
  $("#closeModalBtn").addEventListener("click", closeModal);
  $("#modalOverlay").addEventListener("click", (e) => { if (e.target === $("#modalOverlay")) closeModal(); });

  $("#openNewSectionBtn")?.addEventListener("click", () => {
    openModal("Create Personal Section", `
      <form id="newSectionForm" class="form-stack">
        <label><span>Section Name</span><input name="name" type="text" placeholder="e.g., Daily Routine, Study Hub, Ideas" required /></label>
        <label><span>Icon</span><input name="icon" type="text" value="★" maxlength="4" /></label>
        <label><span>Section Mode</span>
          <select name="section_type" class="input-select">
            <option value="checklist">Checklist & Tasks</option>
            <option value="notes">Notes & Ideas</option>
            <option value="prompts">AI Quick Prompts</option>
          </select>
        </label>
        <label><span>Description (optional)</span><input name="description" type="text" /></label>
        <button type="submit" class="btn-primary">Create Section</button>
      </form>
    `);
    $("#newSectionForm").addEventListener("submit", async (e) => {
      e.preventDefault();
      const body = Object.fromEntries(new FormData(e.target).entries());
      const created = await api("/api/sections", { method: "POST", body: JSON.stringify(body) });
      closeModal();
      toast(`Created section "${created.name}"`);
      await loadCustomSections();
      openCustomSection(created.id);
    });
  });

  $("#openNewProjectBtn").addEventListener("click", () => {
    openModal("Create Project", `
      <form id="newProjectForm" class="form-stack">
        <label><span>Name</span><input name="name" type="text" required /></label>
        <label><span>Description</span><input name="description" type="text" /></label>
        <label><span>Priority</span>
          <select name="priority" class="input-select">
            <option value="medium">Medium</option><option value="high">High</option><option value="urgent">Urgent</option><option value="low">Low</option>
          </select>
        </label>
        <button type="submit" class="btn-primary">Create Project</button>
      </form>
    `);
    $("#newProjectForm").addEventListener("submit", async (e) => {
      e.preventDefault();
      await api("/api/projects", { method: "POST", body: JSON.stringify(Object.fromEntries(new FormData(e.target).entries())) });
      closeModal();
      toast("Project created", "success");
      loadProjectsAndTasks();
    });
  });

  $("#openNewTaskBtn").addEventListener("click", () => {
    const projectOpts = `<option value="">Personal</option>` + state.projects.map((p) => `<option value="${p.id}">${escapeHtml(p.name)}</option>`).join("");
    openModal("Create Task", `
      <form id="newTaskForm" class="form-stack">
        <label><span>Title</span><input name="title" type="text" required /></label>
        <label><span>Project</span><select name="project_id" class="input-select">${projectOpts}</select></label>
        <label><span>Priority</span>
          <select name="priority" class="input-select">
            <option value="medium">Medium</option><option value="high">High</option><option value="urgent">Urgent</option><option value="low">Low</option>
          </select>
        </label>
        <label><span>Set Reminder (optional)</span><input name="remind_at" type="datetime-local" /></label>
        <button type="submit" class="btn-primary">Create Task</button>
      </form>
    `);
    $("#newTaskForm").addEventListener("submit", async (e) => {
      e.preventDefault();
      const body = Object.fromEntries(new FormData(e.target).entries());
      body.project_id = body.project_id ? Number(body.project_id) : null;
      body.remind_at = body.remind_at || null;
      await api("/api/tasks", { method: "POST", body: JSON.stringify(body) });
      closeModal();
      toast(body.remind_at ? "Task & reminder created" : "Task created", "success");
      loadProjectsAndTasks();
      refreshHealth();
    });
  });
}

function bindEvents() {
  $("#brandHomeBtn")?.addEventListener("click", () => switchView("chat"));
  $$(".nav-btn[data-view]").forEach((btn) => btn.addEventListener("click", () => switchView(btn.dataset.view)));
  $$("[data-side-view]").forEach((btn) => {
    btn.addEventListener("click", () => {
      switchView(btn.dataset.sideView);
      const focusSel = btn.dataset.focusEl;
      if (focusSel) {
        setTimeout(() => document.querySelector(focusSel)?.scrollIntoView({ behavior: "smooth", block: "center" }), 120);
      }
    });
  });
  $$("#primaryHubNav .hub-pill").forEach((pill) => {
    pill.addEventListener("click", () => {
      const hub = pill.dataset.hub || "command";
      if (hub === "command") switchView("chat");
      else if (hub === "workspace") switchView("studio");
      else switchView("memory");
    });
  });

  const toggleZenMode = () => {
    const next = !(localStorage.getItem("sara_ui_zen") === "true");
    localStorage.setItem("sara_ui_zen", String(next));
    applyUiPrefs();
    toast(next ? "Zen Focus ON — clutter hidden" : "Zen Focus OFF — full HUD restored", "info");
  };
  $("#zenModeBtn")?.addEventListener("click", toggleZenMode);
  $("#zenSettingsBtn")?.addEventListener("click", toggleZenMode);
  $("#uiThemeSelect")?.addEventListener("change", (e) => {
    localStorage.setItem("sara_ui_theme", e.target.value || "cyan");
    applyUiPrefs();
    toast(`UI Theme: ${e.target.value}`, "success");
  });
  $("#uiDensityBtn")?.addEventListener("click", () => {
    const cur = localStorage.getItem("sara_ui_density") || "comfort";
    const next = cur === "compact" ? "comfort" : "compact";
    localStorage.setItem("sara_ui_density", next);
    applyUiPrefs();
    toast(`UI Density: ${next}`, "info");
  });

  $("#globalProjectFilter")?.addEventListener("change", (e) => {
    state.activeProjectId = e.target.value ? Number(e.target.value) : null;
    loadProjectsAndTasks();
  });

  $("#voiceMicBtn")?.addEventListener("click", toggleVoiceMic);
  $("#stopAudioBtn")?.addEventListener("click", stopSpeaking);

  $("#voiceLoopBtn").addEventListener("click", () => {
    state.handsFreeLoop = !state.handsFreeLoop;
    state.voiceLoop = state.handsFreeLoop;
    $("#voiceLoopBtn").classList.toggle("active", state.handsFreeLoop);
    toast(state.handsFreeLoop ? "Hands-Free Alexa Follow-Up Mode ON" : "Hands-Free Voice Mode OFF");
    if (state.handsFreeLoop && !state.isListening) toggleVoiceMic();
  });

  $("#autoSpeakBtn").addEventListener("click", () => {
    state.autoSpeak = !state.autoSpeak;
    $("#autoSpeakBtn").classList.toggle("active", state.autoSpeak);
    $("#autoSpeakBtn").textContent = state.autoSpeak ? "Auto-Read ON" : "Manual Read";
    $("#settingAutoSpeak").checked = state.autoSpeak;
  });

  $$(".hud-tab-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      $$(".hud-tab-btn").forEach((b) => b.classList.toggle("active", b === btn));
      $$(".hud-deck-pane").forEach((p) => p.classList.toggle("active", p.id === `hud-pane-${btn.dataset.hudTab}`));
    });
  });

  $("#chatInput")?.addEventListener("focus", () => $("#voiceCoreCard")?.classList.add("voice-compact"));
  $("#chatInput")?.addEventListener("blur", () => $("#voiceCoreCard")?.classList.remove("voice-compact"));

  $("#attachClipboardBtn")?.addEventListener("click", async () => {
    try {
      const r = await api("/api/pro/clipboard");
      const txt = (r.text || "").trim();
      if (!txt) return toast("Clipboard is empty", "info");
      const cur = $("#chatInput").value.trim();
      $("#chatInput").value = cur ? `${cur}\n\n${txt}` : `Analyze this clipboard context:\n${txt}`;
      $("#chatInput").focus();
      toast("Clipboard attached to Chatspace", "success");
    } catch (err) {
      toast(err.message, "error");
    }
  });

  $("#modelModeToggleBtn")?.addEventListener("click", () => {
    state.modelOverride = state.modelOverride ? "" : "deepseek-v4.1-flash:cloud";
    const btn = $("#modelModeToggleBtn");
    if (btn) btn.textContent = state.modelOverride ? "CLOUD" : "LOCAL";
    toast(state.modelOverride ? "Switched to DeepSeek Cloud reasoning" : "Switched to Local Qwen2.5", "info");
  });

  $("#sessionSearchInput")?.addEventListener("input", renderSessionsList);

  const startFreshChat = () => {
    state.activeConversationId = null;
    $("#chatMessages").innerHTML = "";
    if ($("#activeSessionLabel")) $("#activeSessionLabel").textContent = "New Session";
    loadConversations();
    switchView("chat");
  };

  $("#newChatBtn")?.addEventListener("click", startFreshChat);
  $("#sidebarNewChatBtn")?.addEventListener("click", startFreshChat);

  $("#clearChatBtn")?.addEventListener("click", () => {
    startFreshChat();
    toast("Chat cleared", "info");
  });

  $("#chatLocalFileBtn")?.addEventListener("click", () => {
    sendChatMessage("list local files in workspace");
  });

  $("#fullscreenBtn")?.addEventListener("click", async () => {
    try {
      if (!document.fullscreenElement) {
        await document.documentElement.requestFullscreen();
      } else {
        await document.exitFullscreen();
      }
    } catch (err) {
      toast(`Fullscreen note: ${err.message}`, "info");
    }
  });

  document.addEventListener("fullscreenchange", () => {
    const lbl = $("#fullscreenLabel");
    if (lbl) lbl.textContent = document.fullscreenElement ? "Exit Full" : "Fullscreen";
  });

  $("#chatCmdMenuBtn")?.addEventListener("click", () => {
    const drawer = $("#chatCmdDrawer");
    const btn = $("#chatCmdMenuBtn");
    if (!drawer || !btn) return;
    const isHidden = drawer.classList.toggle("hidden");
    btn.setAttribute("aria-expanded", String(!isHidden));
  });

  $$(".cmd-drawer-btn").forEach((btn) => {
    btn.addEventListener("click", async () => {
      $("#chatCmdDrawer")?.classList.add("hidden");
      $("#chatCmdMenuBtn")?.setAttribute("aria-expanded", "false");
      if (btn.dataset.prompt) {
        sendChatMessage(btn.dataset.prompt);
      } else if (btn.dataset.winApp) {
        try {
          const r = await api("/api/windows/run", {
            method: "POST",
            body: JSON.stringify({ action: "launch_app", target: btn.dataset.winApp }),
          });
          toast(r.ok ? `Launched ${btn.dataset.winApp} locally` : (r.error || "Launch failed"), r.ok ? "success" : "error");
        } catch (err) {
          toast(`Launch failed: ${err.message}`, "error");
        }
      } else if (btn.dataset.routine) {
        sendChatMessage(`run routine ${btn.dataset.routine}`);
      }
    });
  });

  $("#voice-core-btn")?.addEventListener("click", toggleVoiceMic);
  $("#voice-action-btn")?.addEventListener("click", toggleVoiceMic);
  $("#bar-mic-btn")?.addEventListener("click", toggleVoiceMic);
  $("#hud-open-tasks-btn")?.addEventListener("click", () => switchView("projects"));
  $("#hud-manage-tasks-btn")?.addEventListener("click", () => switchView("projects"));

  $("#winScreenshotBtn")?.addEventListener("click", async () => {
    try {
      const res = await api("/api/windows/run", {
        method: "POST",
        body: JSON.stringify({ action: "screenshot" }),
      });
      toast(`Desktop captured: ${res.path || "saved"}`, "success");
    } catch (err) {
      toast(`Screenshot error: ${err.message}`, "error");
    }
  });

  $("#winMuteBtn")?.addEventListener("click", async () => {
    try {
      const res = await api("/api/windows/run", {
        method: "POST",
        body: JSON.stringify({ action: "volume", target: "mute" }),
      });
      toast(res.status || "System audio muted", "info");
    } catch (err) {
      toast(`Audio error: ${err.message}`, "error");
    }
  });

  $("#hudAgentsBtn")?.addEventListener("click", async () => {
    try {
      const data = await api("/api/agents/status");
      renderAgentSwarmMatrix(data.agents || []);
      const summary = (data.agents || []).map((a) => `${a.name}: ${a.status.toUpperCase()}`).join(" · ");
      toast(summary || "All agents online", "info");
      loadWakeStatus();
    } catch (err) {
      toast(`Agents status error: ${err.message}`, "error");
    }
  });

  $("#captureVisionBtn")?.addEventListener("click", captureScreenVision);
  $("#autofixVisionBtn")?.addEventListener("click", autofixScreenVision);
  $$(".preset-pipe-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      _activeStudioPreset = btn.dataset.preset || "code_audit";
      renderStudioDag(STUDIO_PRESETS[_activeStudioPreset]);
    });
  });
  $("#runStudioPipelineBtn")?.addEventListener("click", runStudioPipeline);
  $("#runHarnessBtn")?.addEventListener("click", runStudioHarness);
  $("#studioL2ModeSelect")?.addEventListener("change", async (e) => {
    try {
      await api("/api/settings", {
        method: "POST",
        body: JSON.stringify({ permission_level2_mode: e.target.value }),
      });
      if ($("#permissionLevel2Select")) $("#permissionLevel2Select").value = e.target.value;
      toast(`Level 2 policy updated: ${e.target.value}`, "success");
    } catch (err) {
      toast(err.message, "error");
    }
  });
  $("#refreshMemoryMatrixBtn")?.addEventListener("click", loadMemoryMatrixView);
  $("#memoryGraphSearchBtn")?.addEventListener("click", loadMemoryMatrixView);
  $("#memoryGraphSearch")?.addEventListener("keydown", (e) => {
    if (e.key === "Enter") { e.preventDefault(); loadMemoryMatrixView(); }
  });
  $("#dockQuickMicBtn")?.addEventListener("click", toggleVoiceMic);
  $("#dockStudioBtn")?.addEventListener("click", () => switchView("studio"));
  $("#dockCollapseBtn")?.addEventListener("click", () => $("#floatingMiniDock")?.classList.add("hidden"));

  $("#add-reminder-quick")?.addEventListener("click", () => {
    switchView("system");
    $$("#settingsTabs .pill-filter").forEach((t) => t.classList.toggle("active", t.dataset.stab === "google"));
    $$(".settings-pane").forEach((p) => p.classList.toggle("active", p.id === "stab-google"));
  });

  $("#toggle-chat-btn")?.addEventListener("click", () => {
    const rail = $("#chatspace-rail");
    const label = $("#toggle-chat-label");
    const btn = $("#toggle-chat-btn");
    if (!rail || !btn) return;
    const hidden = rail.classList.toggle("hidden");
    btn.setAttribute("aria-expanded", String(!hidden));
    if (label) label.textContent = hidden ? "Open Chatspace" : "Hide Chatspace";
    syncRightDockLayout();
  });

  $("#toggle-phone-screen-btn")?.addEventListener("click", () => {
    const phoneRail = $("#phoneScreenRail");
    if (!phoneRail) return;
    phoneRail.classList.toggle("hidden");
    if (!phoneRail.classList.contains("hidden")) loadPcGuildMessages();
    syncRightDockLayout();
  });

  $("#closePhoneScreenBtn")?.addEventListener("click", () => {
    $("#phoneScreenRail")?.classList.add("hidden");
    syncRightDockLayout();
  });

  $$(".pc-guild-chip").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const cmd = btn.dataset.guildCmd;
      if (!cmd) return;
      try {
        await api("/api/phone/guild", { method: "POST", body: JSON.stringify({ sender: "pc", body: cmd, execute: true }) });
        await loadPcGuildMessages();
        if (cmd.includes("phone")) await loadPhoneBridge();
      } catch (err) {
        toast(`Guild command failed: ${err.message}`, "error");
      }
    });
  });

  $("#pcGuildForm")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const input = $("#pcGuildInput");
    const body = (input?.value || "").trim();
    if (!body) return;
    input.value = "";
    try {
      await api("/api/phone/guild", {
        method: "POST",
        body: JSON.stringify({ sender: "pc", body }),
      });
      await loadPcGuildMessages();
    } catch (err) {
      toast(`Guild send failed: ${err.message}`, "error");
    }
  });

  $("#chatForm").addEventListener("submit", (e) => { e.preventDefault(); sendChatMessage($("#chatInput").value); });
  $("#chatInput").addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); sendChatMessage($("#chatInput").value); }
  });
  $$(".chip-btn").forEach((c) => c.addEventListener("click", () => sendChatMessage(c.dataset.prompt)));

  const openCmdPalette = () => {
    $("#cmdPaletteOverlay")?.classList.remove("hidden");
    $("#brainDumpInput")?.focus();
  };
  const closeCmdPalette = () => $("#cmdPaletteOverlay")?.classList.add("hidden");

  $("#openCmdPaletteBtn")?.addEventListener("click", openCmdPalette);
  $("#closeCmdPaletteBtn")?.addEventListener("click", closeCmdPalette);
  $("#cmdPaletteOverlay")?.addEventListener("click", (e) => {
    if (e.target === $("#cmdPaletteOverlay")) closeCmdPalette();
  });

  $$(".cmd-jump-btn").forEach((btn) => {
    btn.addEventListener("click", async () => {
      closeCmdPalette();
      if (btn.dataset.jumpView) switchView(btn.dataset.jumpView);
      else if (btn.dataset.jumpAction === "harness") {
        switchView("studio");
        runStudioHarness();
      } else if (btn.dataset.jumpAction === "clipboard") {
        $("#attachClipboardBtn")?.click();
      } else if (btn.dataset.jumpAction === "sweep") {
        await runDeepCacheSweepUi();
      } else if (btn.dataset.jumpAction === "zen") {
        $("#zenModeBtn")?.click();
      }
    });
  });

  $("#brainDumpForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const text = $("#brainDumpInput").value.trim();
    if (!text) return;
    const cmd = text.toLowerCase();
    if (cmd.startsWith("/")) {
      $("#brainDumpInput").value = "";
      closeCmdPalette();
      if (cmd === "/sweep" || cmd === "/clean") { await runDeepCacheSweepUi(); return; }
      if (cmd === "/zen") { $("#zenModeBtn")?.click(); return; }
      if (cmd === "/stealth" || cmd === "/theme stealth") { localStorage.setItem("sara_ui_theme", "stealth"); applyUiPrefs(); toast("Theme: Matte Stealth", "success"); return; }
      if (cmd === "/cyan" || cmd === "/theme cyan") { localStorage.setItem("sara_ui_theme", "cyan"); applyUiPrefs(); toast("Theme: Holo Cyan", "success"); return; }
      if (cmd === "/terminal" || cmd === "/theme terminal") { localStorage.setItem("sara_ui_theme", "terminal"); applyUiPrefs(); toast("Theme: Phosphor Terminal", "success"); return; }
      if (cmd === "/compact") { $("#uiDensityBtn")?.click(); return; }
      if (cmd === "/eco") { $("#lowMemOptimizeBtn")?.click(); return; }
      if (cmd === "/monitor") { switchView("monitor"); return; }
      if (cmd === "/studio" || cmd === "/agents") { switchView("studio"); return; }
      if (cmd === "/memory") { switchView("memory"); return; }
      if (cmd === "/tasks") { switchView("projects"); return; }
      if (cmd === "/settings") { switchView("system"); return; }
    }
    const res = await api("/api/brain-dump", { method: "POST", body: JSON.stringify({ text, project_id: state.activeProjectId }) });
    $("#brainDumpInput").value = "";
    closeCmdPalette();
    const remCount = (res.reminders_created || []).length;
    toast(`Captured ${res.tasks_created.length} task(s)${remCount ? ` & ${remCount} reminder(s)` : ""}`);
    if (state.activeView === "projects") loadProjectsAndTasks();
    if (state.activeView === "system") loadGoogleAndReminders();
    refreshHealth();
    refreshHudCards();
  });

  document.addEventListener("keydown", (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
      e.preventDefault();
      if ($("#cmdPaletteOverlay")?.classList.contains("hidden")) openCmdPalette();
      else closeCmdPalette();
    }
    if (e.key === "Escape") closeCmdPalette();
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "m") { e.preventDefault(); toggleVoiceMic(); }
  });

  $$("#taskStatusFilters .pill-filter").forEach((pill) => {
    pill.addEventListener("click", () => {
      $$("#taskStatusFilters .pill-filter").forEach((p) => p.classList.remove("active"));
      pill.classList.add("active");
      state.taskStatusFilter = pill.dataset.status;
      loadProjectsAndTasks();
    });
  });

  $("#sectionItemCreateForm")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    if (!state.activeSectionId) return;
    await api(`/api/sections/${state.activeSectionId}/items`, {
      method: "POST",
      body: JSON.stringify({
        title: $("#secItemTitle").value.trim(),
        content: $("#secItemContent").value.trim(),
        priority: $("#secItemPriority").value,
      }),
    });
    $("#secItemTitle").value = "";
    $("#secItemContent").value = "";
    loadCustomSections();
  });

  $("#deleteSectionBtn")?.addEventListener("click", async () => {
    if (!state.activeSectionId) return;
    await api(`/api/sections/${state.activeSectionId}`, { method: "DELETE" });
    state.activeSectionId = null;
    toast("Section deleted");
    await loadCustomSections();
    switchView("chat");
  });

  $("#askJarvisSectionBtn")?.addEventListener("click", () => {
    const sec = state.sections.find((s) => s.id === state.activeSectionId);
    if (!sec) return;
    const summary = sec.items.map((i) => `- ${i.title}${i.is_done ? " (done)" : ""}`).join("\n");
    switchView("chat");
    sendChatMessage(`Help me organize my "${sec.name}" section:\n${summary}`);
  });

  $("#settingVoicePitch").addEventListener("input", (e) => { $("#pitchValLabel").textContent = e.target.value; });
  $("#settingVoiceRate").addEventListener("input", (e) => { $("#rateValLabel").textContent = e.target.value; });

  $$("#settingsTabs .pill-filter").forEach((tab) => {
    tab.addEventListener("click", () => {
      $$("#settingsTabs .pill-filter").forEach((t) => t.classList.remove("active"));
      tab.classList.add("active");
      $$(".settings-pane").forEach((p) => p.classList.remove("active"));
      $(`#stab-${tab.dataset.stab}`).classList.add("active");
    });
  });

  $("#refreshSpecsBtn").addEventListener("click", async () => {
    await loadSettings();
    toast("Specifications refreshed");
  });

  $("#exportDataBtn").addEventListener("click", async () => {
    const [projects, tasks, sections, settingsData] = await Promise.all([
      api("/api/projects"),
      api("/api/tasks"),
      api("/api/sections"),
      api("/api/settings"),
    ]);
    const blob = new Blob([JSON.stringify({ projects, tasks, sections, settings: settingsData.settings }, null, 2)], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `sara-agent-backup-${new Date().toISOString().slice(0, 10)}.json`;
    a.click();
    URL.revokeObjectURL(url);
    toast("Backup exported");
  });

  $("#voiceSettingsForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    state.autoSpeak = $("#settingAutoSpeak").checked;
    $("#autoSpeakBtn").classList.toggle("active", state.autoSpeak);
    $("#autoSpeakBtn").textContent = state.autoSpeak ? "🔊 Voice ON" : "🔇 Muted";
    state.voiceSettings = {
      engine: $("#settingVoiceEngine").value,
      voice_name: $("#settingVoiceName").value,
      pitch: Number($("#settingVoicePitch").value),
      rate: Number($("#settingVoiceRate").value),
    };
    state.voiceLanguage = $("#voiceLanguageSelect")?.value || "auto";
    if ($("#hudLangBadge")) $("#hudLangBadge").textContent = `LANG: ${String(state.voiceLanguage).toUpperCase()}`;
    await api("/api/settings", {
      method: "POST",
      body: JSON.stringify({
        voice_engine: state.voiceSettings.engine,
        voice_name: state.voiceSettings.voice_name,
        voice_pitch: String(state.voiceSettings.pitch),
        voice_rate: String(state.voiceSettings.rate),
        voice_auto_speak: String(state.autoSpeak),
        voice_language: state.voiceLanguage,
      }),
    });
    toast("Voice settings saved");
  });

  $("#voiceLanguageSelect")?.addEventListener("change", async () => {
    state.voiceLanguage = $("#voiceLanguageSelect").value || "auto";
    if ($("#hudLangBadge")) $("#hudLangBadge").textContent = `LANG: ${String(state.voiceLanguage).toUpperCase()}`;
    await api("/api/settings", {
      method: "POST",
      body: JSON.stringify({ voice_language: state.voiceLanguage }),
    }).catch(() => {});
    toast(`Language set to ${state.voiceLanguage.toUpperCase()}`, "info");
  });

  const applyVoicePreset = async (presetName, testLine) => {
    try {
      const res = await api("/api/voice/preset", {
        method: "POST",
        body: JSON.stringify({ preset: presetName }),
      });
      await loadSettings();
      speakCharacterVoice(testLine);
      toast(`${res.label || presetName} activated!`, "success");
    } catch (err) {
      toast(`Voice preset switch failed: ${err.message}`, "error");
    }
  };

  $("#settingVoiceEngine")?.addEventListener("change", (e) => {
    populateVoiceSelectForEngine(e.target.value);
    state.voiceSettings.engine = e.target.value;
    state.voiceSettings.voice_name = $("#settingVoiceName")?.value || state.voiceSettings.voice_name;
  });

  $("#settingVoiceName")?.addEventListener("change", (e) => {
    switchVoiceModelUi($("#settingVoiceEngine")?.value || "piper", e.target.value, false);
  });

  $$("#voiceCatalogTabs [data-vcat]").forEach((btn) => {
    btn.addEventListener("click", () => {
      $$("#voiceCatalogTabs [data-vcat]").forEach((b) => b.classList.toggle("active", b === btn));
      renderVoiceCatalog(btn.dataset.vcat || "all");
    });
  });

  $("#voiceInstallAllBtn")?.addEventListener("click", async () => {
    const btn = $("#voiceInstallAllBtn");
    if (btn) btn.textContent = "Installing...";
    try {
      await api("/api/voice/install", { method: "POST", body: JSON.stringify({ install_all: true }) });
      toast("All curated Piper & Kokoro voice models installed!", "success");
      await loadSettings();
    } catch (err) {
      toast(`Voice install error: ${err.message}`, "error");
    } finally {
      if (btn) btn.textContent = "Install All";
    }
  });

  $("#voiceTestAllBtn")?.addEventListener("click", async () => {
    const btn = $("#voiceTestAllBtn");
    const box = $("#voiceTestAllBox");
    const badge = $("#voiceTestSummaryBadge");
    if (btn) btn.textContent = "Testing...";
    if (badge) badge.textContent = "Synthesizing every voice + STT roundtrip...";
    try {
      const rep = await api("/api/voice/test-all", {
        method: "POST",
        body: JSON.stringify({ include_all_kokoro: true, verify_stt_roundtrip: true }),
      });
      if (badge) {
        badge.textContent = `${rep.passed_voices}/${rep.total_voices} PASS (${rep.pass_rate}%) · STT: ${rep.stt_roundtrip?.passed ? `OK "${rep.stt_roundtrip.transcript}"` : "CHECK"}`;
      }
      if (box) {
        box.innerHTML = (rep.results || []).map((r) => `
          <div class="flex items-center justify-between p-1.5 rounded bg-dark-surface-container-lowest border border-dark-outline-variant">
            <span class="truncate">${escapeHtml(r.engine)}:${escapeHtml(r.voice_name)}</span>
            <span class="${r.passed ? "text-success" : "text-dark-error"} shrink-0">${r.passed ? `PASS ${r.latency_ms}ms` : "FAIL"}</span>
          </div>
        `).join("");
      }
      toast(`Tested ${rep.total_voices} voices: ${rep.passed_voices} passed (${rep.pass_rate}%)`, rep.ok ? "success" : "error");
    } catch (err) {
      toast(`Voice test-all failed: ${err.message}`, "error");
    } finally {
      if (btn) btn.textContent = "Test All Voices";
    }
  });

  $("#voiceTrainSuiteBtn")?.addEventListener("click", async () => {
    const btn = $("#voiceTrainSuiteBtn");
    if (btn) btn.textContent = "Training...";
    try {
      const res = await api("/api/voice/train-suite", { method: "POST" });
      toast(`Voice Suite Trained: ${res.voice_verification?.passed_voices}/${res.voice_verification?.total_voices} voices OK · ${res.trained_dataset_turns} dataset turns`, "success");
      loadStorageAndBackups();
      loadVoiceCatalog();
    } catch (err) {
      toast(`Voice training failed: ${err.message}`, "error");
    } finally {
      if (btn) btn.textContent = "Train Voice Model";
    }
  });

  $("#kokoroPresetBtn")?.addEventListener("click", () =>
    applyVoicePreset("kokoro_hd", "Kokoro H D natural voice activated, Boss. Ready in English and Tamil.")
  );
  $("#boldVoicePresetBtn")?.addEventListener("click", () =>
    applyVoicePreset("bold_high", "Bold high pitch voice activated, Boss. Systems are fast and ready.")
  );
  $("#alexaPresetBtn")?.addEventListener("click", () =>
    applyVoicePreset("alexa_crisp", "Alexa crisp assistant voice online, Boss. Listening in multilingual mode.")
  );
  $("#jarvisPresetBtn")?.addEventListener("click", () =>
    applyVoicePreset("jarvis_calm", "Hey JARVIS mode online, Boss. All systems operational.")
  );

  $("#saveWakeWordsBtn")?.addEventListener("click", async () => {
    const raw = $("#wakeWordsInput")?.value || "Hey SARA, SARA";
    const res = await api("/api/voice/wake-words", {
      method: "POST",
      body: JSON.stringify({ wake_words: raw }),
    });
    if ($("#wakeWordsInput") && Array.isArray(res.wake_words)) {
      $("#wakeWordsInput").value = res.wake_words.join(", ");
    }
    toast(`Strict wake words locked: ${(res.wake_words || []).join(", ")}`, "success");
    loadWakeStatus();
  });

  $("#wakeToggleBtn")?.addEventListener("click", async () => {
    const cur = $("#wakeToggleBtn").dataset.enabled === "true";
    const res = await api("/api/voice/wake-toggle", { method: "POST", body: JSON.stringify({ enabled: !cur }) });
    toast(res.running ? 'Wake Word "SARA" Activated!' : 'Wake Word "SARA" Paused', "success");
    loadWakeStatus();
  });

  $("#wakeCalibrateBtn")?.addEventListener("click", async () => {
    toast('Speak clearly: say "SARA" now (2.5s)...', "info");
    try {
      const res = await api("/api/voice/wake-calibrate", { method: "POST" });
      toast(
        res.matched
          ? `Trained! Heard "${res.transcript}" (threshold ${res.threshold})`
          : `Heard "${res.transcript || "silence"}" — tuned threshold ${res.threshold}`,
        res.matched ? "success" : "info"
      );
      loadWakeStatus();
    } catch (err) {
      toast(`Calibration error: ${err.message}`, "error");
    }
  });

  $("#testVoiceBtn")?.addEventListener("click", () => {
    state.voiceSettings = {
      engine: $("#settingVoiceEngine").value,
      voice_name: $("#settingVoiceName").value,
      pitch: Number($("#settingVoicePitch").value),
      rate: Number($("#settingVoiceRate").value),
    };
    speakCharacterVoice("Good evening, Boss. Strict Hey SARA voice core is online in full screen mode.");
  });

  $("#settingsForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    await api("/api/settings", {
      method: "POST",
      body: JSON.stringify({
        ollama_base_url: $("#settingOllamaUrl").value.trim(),
        ollama_model: $("#settingOllamaModel").value.trim(),
        ollama_embed_model: $("#settingEmbedModel").value.trim(),
        ollama_num_ctx: String($("#settingNumCtx").value || 4096),
        ollama_keep_alive: $("#settingKeepAlive").value.trim() || "30m",
        persona_prompt: $("#settingPersona").value.trim(),
      }),
    });
    toast("Model settings saved");
    refreshHealth();
    loadSettings();
  });

  $("#workspaceSettingsForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    await api("/api/settings", {
      method: "POST",
      body: JSON.stringify({ workspace_root: $("#settingWorkspaceRoot").value.trim() }),
    });
    toast("Workspace path saved");
  });

  $("#permissionLevel2Select")?.addEventListener("change", async () => {
    const mode = $("#permissionLevel2Select").value || "auto";
    await api("/api/settings", {
      method: "POST",
      body: JSON.stringify({ permission_level2_mode: mode }),
    });
    toast(`Level 2 permission policy: ${mode === "auto" ? "Automatic" : "Explicit Confirmation"}`, "success");
  });

  $("#uploadGoogleCredsBtn")?.addEventListener("click", async () => {
    const file = $("#googleCredsFile")?.files?.[0];
    if (!file) { toast("Select a credentials.json file first"); return; }
    const fd = new FormData();
    fd.append("file", file);
    const res = await fetch("/api/google/credentials", { method: "POST", body: fd });
    if (!res.ok) { toast("Invalid credentials.json"); return; }
    toast("Google credentials uploaded");
    loadGoogleAndReminders();
  });

  $("#connectGoogleBtn")?.addEventListener("click", async () => {
    toast("Opening Google sign-in window...");
    try {
      const res = await api("/api/google/connect", { method: "POST" });
      toast(`Google connected: ${res.email || "Account linked"}`, "success");
      loadGoogleAndReminders();
    } catch (err) {
      toast(err.message, "error");
    }
  });

  $("#refreshEmailsBtn")?.addEventListener("click", loadGoogleAndReminders);

  $("#reminderCreateForm")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const title = $("#reminderTitleInput").value.trim();
    const remindAt = $("#reminderTimeInput").value || null;
    if (!title) return;
    await api("/api/reminders", { method: "POST", body: JSON.stringify({ title, remind_at: remindAt }) });
    $("#reminderTitleInput").value = "";
    $("#reminderTimeInput").value = "";
    toast("Reminder set", "success");
    loadGoogleAndReminders();
  });

  $("#savePhoneNtfyBtn")?.addEventListener("click", async () => {
    const ntfy_url = $("#phoneNtfyInput").value.trim();
    await api("/api/phone/ntfy", { method: "POST", body: JSON.stringify({ ntfy_url }) });
    toast("Phone push URL saved", "success");
    loadPhoneBridge();
  });

  $("#rotatePhoneTokenBtn")?.addEventListener("click", async () => {
    const status = await api("/api/phone/status");
    await api("/api/phone/token/rotate", {
      method: "POST",
      headers: { "X-Sara-Phone-Token": status.pairing_token },
    });
    toast("Phone security token rotated", "success");
    loadPhoneBridge();
  });

  $("#hudRunBossBtn")?.addEventListener("click", async () => {
    try {
      const res = await api("/api/boss/run-pending", { method: "POST" });
      toast(`Boss Brain ran ${res.count || 0} queued task(s)`, "success");
      refreshHudCards();
    } catch (err) {
      toast(`Boss queue error: ${err.message}`, "error");
    }
  });

  $("#refreshPhoneMsgsBtn")?.addEventListener("click", loadPhoneBridge);
  $("#fetchPhoneDeviceBtn")?.addEventListener("click", async () => {
    try {
      const res = await api("/api/phone/request-device", { method: "POST" });
      if (res.phone_device && res.phone_device.device_name) {
        renderPhoneDeviceDemo({ ...res.phone_device, connected: res.phone_connected });
      }
      toast(res.requested ? "Fetched original details from linked phone!" : "No phone connected live — open SARA AGENT on phone.");
      await loadPhoneBridge();
    } catch (err) {
      toast(`Fetch failed: ${err.message}`, "error");
    }
  });

  $("#phoneSendForm")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const channel = $("#phoneSendChannel").value;
    const phone_number = $("#phoneSendTo").value.trim();
    const body = $("#phoneSendBody").value.trim();
    if (!body) return;
    await api("/api/phone/send", {
      method: "POST",
      body: JSON.stringify({ channel, phone_number, title: "SARA AGENT", body }),
    });
    $("#phoneSendBody").value = "";
    toast(channel === "sms" ? "SMS queued for phone" : "Notification pushed", "success");
    loadPhoneBridge();
  });

  $("#testOllamaBtn").addEventListener("click", async () => {
    const data = await api("/api/settings");
    $("#ollamaDiagResult").textContent = data.ollama.connected
      ? `Connected (${data.ollama.models.length} models).`
      : `Offline: ${data.ollama.error || "Start Ollama to use local LLM."}`;
  });
}

function setupSelectionReadPopup() {
  const popup = $("#selectionReadPopup");
  const chatBox = $("#chatMessages");
  let selectedText = "";

  const hidePopup = () => {
    popup.classList.add("hidden");
    selectedText = "";
  };

  const checkSelection = () => {
    const sel = window.getSelection();
    const text = (sel ? sel.toString() : "").trim();
    if (!text || !sel.rangeCount) {
      hidePopup();
      return;
    }
    const anchor = sel.anchorNode;
    if (!anchor || !chatBox.contains(anchor)) {
      hidePopup();
      return;
    }
    const rect = sel.getRangeAt(0).getBoundingClientRect();
    if (!rect || (rect.width === 0 && rect.height === 0)) {
      hidePopup();
      return;
    }
    selectedText = text;
    popup.style.left = `${Math.max(12, Math.min(window.innerWidth - 150, rect.left + rect.width / 2 - 65))}px`;
    popup.style.top = `${Math.max(12, rect.top - 42)}px`;
    popup.classList.remove("hidden");
  };

  chatBox.addEventListener("mouseup", () => setTimeout(checkSelection, 10));
  chatBox.addEventListener("keyup", () => setTimeout(checkSelection, 10));

  popup.addEventListener("mousedown", (e) => {
    e.preventDefault();
  });

  popup.addEventListener("click", () => {
    const textToRead = selectedText;
    hidePopup();
    window.getSelection()?.removeAllRanges();
    if (textToRead) speakCharacterVoice(textToRead);
  });

  document.addEventListener("mousedown", (e) => {
    if (e.target !== popup && !chatBox.contains(e.target)) {
      hidePopup();
    }
  });
}

function startIstClock() {
  const timeEl = $("#istClockTime");
  const dateEl = $("#istClockDate");
  if (!timeEl || !dateEl) return;

  const timeFmt = new Intl.DateTimeFormat("en-IN", {
    timeZone: "Asia/Kolkata",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hour12: true,
  });
  const dateFmt = new Intl.DateTimeFormat("en-IN", {
    timeZone: "Asia/Kolkata",
    weekday: "long",
    day: "2-digit",
    month: "short",
    year: "numeric",
  });

  const tick = () => {
    const now = new Date();
    timeEl.textContent = `${timeFmt.format(now).toUpperCase()} IST`;
    dateEl.textContent = dateFmt.format(now);
  };
  tick();
  setInterval(tick, 1000);
}

async function checkDueReminders() {
  try {
    const pending = await api("/api/reminders?status=pending");
    const now = Date.now();
    for (const r of pending) {
      const due = Date.parse(r.remind_at);
      if (!Number.isNaN(due) && due <= now) {
        toast(`⏰ Reminder: ${r.title}`);
        await api(`/api/reminders/${r.id}`, { method: "PATCH", body: JSON.stringify({ status: "triggered" }) });
      }
    }
  } catch (_) {}
}

async function refreshHudCards() {
  try {
    const [rems, tasks, activity, phone] = await Promise.all([
      api("/api/reminders?status=pending"),
      api("/api/tasks"),
      api("/api/activity?limit=4"),
      api("/api/phone/status"),
    ]);

    const openTasks = tasks.filter((t) => t.status !== "done");
    if ($("#hudRemBadge")) $("#hudRemBadge").textContent = String(rems.length);
    if ($("#hudRemindersCount")) $("#hudRemindersCount").textContent = `${rems.length} DUE`;
    if ($("#hudTasksBadge")) $("#hudTasksBadge").textContent = String(openTasks.length);
    if ($("#hudPhoneStatus")) $("#hudPhoneStatus").textContent = phone.ntfy_url ? "LIVE" : "READY";

    const remBox = $("#hudRemindersList");
    if (remBox) {
      remBox.innerHTML = rems.slice(0, 3).map((r) => `
        <div class="spec-row">
          <span>${escapeHtml(r.title)}</span>
          <span class="mono" style="color:var(--tertiary)">${escapeHtml(r.remind_at.replace("T", " ").slice(11, 16))}</span>
        </div>
      `).join("") || `<div class="muted">No pending reminders.</div>`;
    }

    const taskBox = $("#hudTasksList");
    if (taskBox) {
      taskBox.innerHTML = openTasks.slice(0, 3).map((t) => `
        <div class="spec-row">
          <span>#${t.id} ${escapeHtml(t.title)}</span>
          <span class="badge prio-${escapeHtml(t.priority)}">${escapeHtml(t.priority)}</span>
        </div>
      `).join("") || `<div class="muted">All tasks completed.</div>`;
    }

    const logBox = $("#hudExecLog");
    if (logBox) {
      logBox.innerHTML = activity.map((a) => `
        <div class="exec-log-row">
          <span>${escapeHtml((a.created_at || "").slice(11, 19))} · ${escapeHtml(a.summary)}</span>
          <span style="color:var(--primary)">ok</span>
        </div>
      `).join("") || `<div class="muted">No events logged yet.</div>`;
    }

    const currentConv = _cachedConversations.find((c) => c.id === state.activeConversationId);
    if ($("#activeSessionLabel")) {
      $("#activeSessionLabel").textContent = currentConv ? currentConv.title : "New Session";
    }
  } catch (_) {}
}

async function init() {
  window.addEventListener("unhandledrejection", (ev) => {
    toast(ev.reason?.message || "Unexpected error intercepted safely", "error");
  });
  window.addEventListener("error", (ev) => {
    if (ev.message) toast(`UI Shield: ${ev.message}`, "error");
  });

  applyUiPrefs();
  syncHubNavigation("chat");
  bindEvents();
  setupModals();
  setupSelectionReadPopup();
  startIstClock();
  startHoloWaveEngine();
  initBilingualSpectrum();
  await Promise.all([
    refreshHealth(),
    loadProjectFilterOptions(),
    loadCustomSections(),
    loadConversations(),
    loadApprovals(),
    loadSettings(),
  ]);
  await refreshHudCards();
  await refreshProTelemetry();
  await refreshMk6Kpis();
  await checkPhoneLivePresence();
  connectLiveSync();
  setInterval(() => {
    if (document.hidden || state.isListening) return;
    refreshHealth();
    refreshHudCards();
    refreshProTelemetry();
  }, 15000);
  setInterval(() => {
    if (!document.hidden && !state.isListening) checkDueReminders();
  }, 30000);
}

function syncRightDockLayout() {
  const dock = $("#rightSideDock");
  const stage = $("#voice-hud-stage");
  const chatHidden = $("#chatspace-rail")?.classList.contains("hidden") ?? true;
  const phoneHidden = $("#phoneScreenRail")?.classList.contains("hidden") ?? true;
  const bothHidden = chatHidden && phoneHidden;
  if (dock) dock.classList.toggle("hidden", bothHidden);
  if (stage) {
    stage.classList.toggle("lg:col-span-12", bothHidden);
    stage.classList.toggle("lg:col-span-7", !bothHidden);
  }
}

function renderPhoneDeviceDemo(dev) {
  const connected = Boolean(dev.connected);
  const frame = $("#phoneDemoFrame");
  const dot = $("#phoneDemoDot");
  const statusText = $("#phoneDemoStatusText");
  const icon = $("#phoneDemoIcon");
  const nameEl = $("#phoneDemoName");
  const modelEl = $("#phoneDemoModel");
  const metaEl = $("#phoneDemoMeta");
  const liveTag = $("#phoneDemoLiveTag");
  const specsEl = $("#phoneDeviceSpecs");
  if (!frame) return;

  frame.classList.toggle("border-success", connected);
  frame.classList.toggle("border-dark-primary/60", !connected);
  if (dot) {
    dot.classList.toggle("bg-success", connected);
    dot.classList.toggle("bg-dark-tertiary", !connected);
  }
  if (statusText) statusText.textContent = connected ? "CONNECTED" : "STANDBY";
  if (icon) icon.textContent = connected ? "phonelink_ring" : "smartphone";
  if (nameEl) nameEl.textContent = dev.device_name || "No Phone Linked";
  if (modelEl) modelEl.textContent = `${dev.device_model || "--"} · ${dev.os_version || "--"}`;
  if (metaEl) metaEl.innerHTML = `<span>${escapeHtml(dev.battery || "--")}</span><span>${escapeHtml(dev.network || "--")}</span>`;
  if (liveTag) {
    liveTag.textContent = connected ? "● Live Connected" : "Last Seen / Waiting";
    liveTag.style.color = connected ? "#22c55e" : "";
  }
  if (specsEl) {
    specsEl.innerHTML = `
      <div class="p-2 rounded bg-dark-surface-container border border-dark-outline-variant"><div class="text-[10px] text-dark-on-surface-variant">Phone</div><div class="font-bold truncate">${escapeHtml(dev.device_name || "--")}</div></div>
      <div class="p-2 rounded bg-dark-surface-container border border-dark-outline-variant"><div class="text-[10px] text-dark-on-surface-variant">Model</div><div class="font-mono font-bold truncate">${escapeHtml(dev.device_model || "--")}</div></div>
      <div class="p-2 rounded bg-dark-surface-container border border-dark-outline-variant"><div class="text-[10px] text-dark-on-surface-variant">OS</div><div class="font-bold truncate">${escapeHtml(dev.os_version || "--")}</div></div>
      <div class="p-2 rounded bg-dark-surface-container border border-dark-outline-variant"><div class="text-[10px] text-dark-on-surface-variant">Battery</div><div class="font-bold truncate">${escapeHtml(dev.battery || "--")}</div></div>
      <div class="p-2 rounded bg-dark-surface-container border border-dark-outline-variant"><div class="text-[10px] text-dark-on-surface-variant">Network</div><div class="font-bold truncate">${escapeHtml(dev.network || "--")}</div></div>
      <div class="p-2 rounded bg-dark-surface-container border border-dark-outline-variant"><div class="text-[10px] text-dark-on-surface-variant">IP / Screen</div><div class="font-mono font-bold truncate">${escapeHtml(dev.ip || "--")} ${dev.screen && dev.screen !== "--" ? "· " + escapeHtml(dev.screen) : ""}</div></div>
    `;
  }
}

let _phoneWasConnected = false;
function handlePhonePresence(connected, showPopup = true) {
  const dot = $("#phoneLinkDot");
  if (dot) {
    dot.classList.toggle("bg-success", connected);
    dot.classList.toggle("bg-dark-outline", !connected);
  }
  if (connected && !_phoneWasConnected) {
    $("#phoneScreenRail")?.classList.remove("hidden");
    syncRightDockLayout();
    loadPcGuildMessages();
    if (showPopup) toast("📱 Phone Connected — SARA AGENT ON PHONE is Live!", "success");
  }
  _phoneWasConnected = connected;
}

async function checkPhoneLivePresence() {
  try {
    const st = await api("/api/phone/status");
    handlePhonePresence(Boolean(st.phone_connected), false);
  } catch (_) {}
}

async function loadPcGuildMessages() {
  const box = $("#pcGuildMessages");
  if (!box) return;
  try {
    const msgs = await api("/api/phone/guild");
    if (!msgs.length) {
      box.innerHTML = `<div class="text-xs text-dark-on-surface-variant">No Guild messages yet. Say hi to your phone!</div>`;
      return;
    }
    box.innerHTML = msgs.map((m) => {
      const isPc = m.sender === "pc";
      return `
        <div class="flex flex-col ${isPc ? "items-end" : "items-start"}">
          <div class="max-w-[85%] rounded-lg px-3 py-1.5 text-xs ${isPc ? "bg-dark-primary-container text-dark-on-primary-container" : "bg-dark-surface-container border border-dark-outline-variant text-dark-on-surface"}">
            <span class="font-bold uppercase text-[10px] opacity-75 mr-1">${isPc ? "PC" : "PHONE"}:</span>
            ${escapeHtml(m.body)}
          </div>
        </div>
      `;
    }).join("");
    box.scrollTop = box.scrollHeight;
  } catch (_) {}
}

let _pcWs = null;
let _pcWsTimer = null;
function connectLiveSync() {
  if (_pcWs && (_pcWs.readyState === 0 || _pcWs.readyState === 1)) return;
  clearTimeout(_pcWsTimer);
  try {
    const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
    const ws = new WebSocket(`${proto}//${window.location.host}/api/phone/ws/live`);
    _pcWs = ws;
    let pingTimer = null;
    ws.onopen = () => {
      clearInterval(pingTimer);
      pingTimer = setInterval(() => {
        if (ws.readyState === 1) ws.send("ping");
      }, 20000);
    };
    ws.onmessage = (ev) => {
      try {
        const msg = JSON.parse(ev.data || "{}");
        if (msg.event === "pong" || msg.event === "ping") return;
        if (msg.event === "phone.connected" || (msg.event === "connected" && msg.data?.phone_connected)) {
          handlePhonePresence(true, msg.event === "phone.connected");
          loadPhoneBridge();
          return;
        }
        if (msg.event === "phone.device_updated") {
          renderPhoneDeviceDemo(msg.data || {});
          return;
        }
        if (msg.event === "phone.disconnected") {
          handlePhonePresence(Boolean(msg.data?.connected), false);
          loadPhoneBridge();
          return;
        }
        if (msg.event === "guild.message") {
          loadPcGuildMessages();
          if (msg.data?.sender === "phone") {
            toast(`⚔ Guild (Phone): ${msg.data.body}`, "success");
          }
          return;
        }
      } catch (_) {}
      refreshHudCards();
      if (state.activeView === "projects") loadProjectsAndTasks();
      if (state.activeView === "system") loadGoogleAndReminders();
    };
    ws.onclose = () => {
      clearInterval(pingTimer);
      _pcWs = null;
      _pcWsTimer = setTimeout(connectLiveSync, 5000);
    };
  } catch (_) {}
}

/* ---------------- MK-V PRO UI MODULES (Concepts 1-4) ---------------- */

const STUDIO_PRESETS = {
  code_audit: [
    { agent_id: "memory_agent", label: "Memory Vault: Recall Recent Work", instruction: "SARA" },
    { agent_id: "code_agent", label: "Code Agent: Git & Workspace Scan", instruction: "Check git workspace status and project readiness" },
    { agent_id: "windows_agent", label: "Windows Agent: System & CPU Telemetry", instruction: "Check system CPU and RAM usage" },
    { agent_id: "boss_brain", label: "Boss Brain: Log Audit Completion", instruction: "Record MK-V code & telemetry audit summary" },
  ],
  briefing_sync: [
    { agent_id: "web_agent", label: "Web & FX Agent: Live USD -> INR", instruction: "Convert 100 USD to INR" },
    { agent_id: "phone_guild", label: "Android Guild: Linked Device Check", instruction: "Fetch linked phone status and battery" },
    { agent_id: "boss_brain", label: "Boss Brain: Queue Daily Brief", instruction: "Prepare Boss daily briefing summary" },
  ],
};
let _activeStudioPreset = "code_audit";

function initBilingualSpectrum() {
  const enBox = $("#enSpectrumBars");
  const taBox = $("#taSpectrumBars");
  if (!enBox || !taBox) return;
  const barCount = 18;
  enBox.innerHTML = Array.from({ length: barCount }, (_, i) => `<div class="spectrum-bar flex-1" data-idx="${i}" style="height:22%"></div>`).join("");
  taBox.innerHTML = Array.from({ length: barCount }, (_, i) => `<div class="spectrum-bar tamil flex-1" data-idx="${i}" style="height:18%"></div>`).join("");

  setInterval(() => {
    const activeLevel = state.isListening
      ? Math.max(0.35, holoWaveState.micLevel || 0.45)
      : (state.currentAudio || window.speechSynthesis?.speaking ? 0.65 : 0.14);
    const t = Date.now() / 220;
    $$("#enSpectrumBars .spectrum-bar").forEach((b, i) => {
      const h = Math.round(Math.max(15, Math.min(98, (Math.sin(t + i * 0.55) * 0.5 + 0.5) * 100 * activeLevel + 12)));
      b.style.height = `${h}%`;
    });
    $$("#taSpectrumBars .spectrum-bar").forEach((b, i) => {
      const h = Math.round(Math.max(12, Math.min(94, (Math.cos(t * 0.85 + i * 0.6) * 0.5 + 0.5) * 88 * activeLevel + 10)));
      b.style.height = `${h}%`;
    });
    if ($("#enDbLabel")) $("#enDbLabel").textContent = `${Math.round(38 + activeLevel * 32)} dB`;
    if ($("#taDbLabel")) $("#taDbLabel").textContent = `${Math.round(30 + activeLevel * 28)} dB`;
  }, 150);
}

function renderAgentSwarmMatrix(agents) {
  const grid = $("#hudAgentMatrix");
  if (!grid || !Array.isArray(agents)) return;
  const shortNames = {
    voice_agent: "Voice",
    code_agent: "Code",
    windows_agent: "Windows",
    memory_agent: "Memory",
    web_agent: "Web FX",
    boss_brain: "Boss Brain",
    phone_guild: "Android",
  };
  grid.innerHTML = agents.map((a) => {
    const st = String(a.status || "ready").toUpperCase();
    const isHot = ["LISTENING", "ACTIVE", "CONNECTED", "ONLINE"].includes(st);
    return `
      <button type="button" data-agent-dispatch="${escapeHtml(a.id)}" title="${escapeHtml(a.role || a.detail || "")}" class="agent-node-pill text-left px-2.5 py-2 rounded bg-dark-surface-container/90 border border-dark-outline-variant flex flex-col gap-1">
        <div class="flex items-center justify-between gap-1">
          <span class="font-headline text-[11px] font-bold text-dark-on-surface truncate">${escapeHtml(shortNames[a.id] || a.name)}</span>
          <span class="w-2 h-2 rounded-full ${isHot ? "bg-success" : "bg-dark-primary"}"></span>
        </div>
        <div class="font-mono text-[10px] ${isHot ? "text-success" : "text-dark-primary"} truncate">${escapeHtml(st)} · ${a.dispatch_count || 0}</div>
      </button>
    `;
  }).join("");

  $$("[data-agent-dispatch]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const aid = btn.dataset.agentDispatch;
      const sampleMap = {
        voice_agent: "Confirm voice agent readiness in 1 sentence",
        code_agent: "Check git workspace status",
        windows_agent: "Check system CPU and RAM usage",
        memory_agent: "SARA",
        web_agent: "Convert 100 USD to INR",
        boss_brain: "Review open Boss queue status",
        phone_guild: "Fetch linked phone status",
      };
      toast(`Dispatching ${aid}...`, "info");
      try {
        const res = await api("/api/agents/dispatch", {
          method: "POST",
          body: JSON.stringify({ agent_id: aid, instruction: sampleMap[aid] || "status" }),
        });
        appendMessageBubble("assistant", `[${res.agent_name || aid}] ${res.output || "Completed."}`, res.tool_events || [], res.model_used || "");
        refreshProTelemetry();
      } catch (err) {
        toast(err.message, "error");
      }
    });
  });
}

async function refreshProTelemetry() {
  try {
    const [tel, agentsData] = await Promise.all([
      api("/api/pro/telemetry"),
      api("/api/agents/status"),
    ]);
    renderAgentSwarmMatrix(agentsData.agents || []);
    renderAgentCommandCenter(agentsData.agents || [], agentsData.history || []);

    const modelShort = String(tel.active_model || "qwen2.5:7b").toUpperCase();
    if ($("#hdrModelBadge")) $("#hdrModelBadge").textContent = modelShort;
    if ($("#dockModelText")) $("#dockModelText").textContent = modelShort;
    if ($("#dockTelemetryText")) {
      const gpuPart = tel.gpu?.available ? ` · GPU ${tel.gpu.utilization_percent}%` : "";
      $("#dockTelemetryText").textContent = `CPU ${tel.cpu_percent}%${gpuPart} · RAM ${tel.ram_used_gb}/${tel.ram_total_gb} GB`;
    }
    if ($("#hudMiniCpu")) $("#hudMiniCpu").textContent = `${tel.cpu_percent ?? "--"}%`;
    if ($("#hudMiniGpu")) $("#hudMiniGpu").textContent = tel.gpu?.available ? `${tel.gpu.utilization_percent}% (${tel.gpu.temperature_c}°C)` : "N/A";
    if ($("#hudMiniRam")) $("#hudMiniRam").textContent = `${tel.ram_percent ?? "--"}%`;
    if ($("#hudMiniNet") && tel.network) $("#hudMiniNet").textContent = `${Math.round(tel.network.download_kbps || 0)}↓/${Math.round(tel.network.upload_kbps || 0)}↑ KB/s`;
    if ($("#hudMiniCloud")) $("#hudMiniCloud").textContent = modelShort;
    if ($("#studioL2ModeSelect") && tel.permission_level2_mode) {
      $("#studioL2ModeSelect").value = tel.permission_level2_mode;
    }
    if ($("#proUsdInrValue") && tel.fx_usd_inr) {
      $("#proUsdInrValue").textContent = `₹${Number(tel.fx_usd_inr).toFixed(2)}`;
    }
    if ($("#proBriefCounts")) {
      $("#proBriefCounts").innerHTML = `
        <div>Open Tasks: <strong>${(tel.open_tasks || []).length}</strong></div>
        <div>Reminders: <strong>${(tel.pending_reminders || []).length}</strong></div>
        <div>Approvals: <strong style="color:var(--tertiary)">${tel.pending_approvals || 0}</strong></div>
      `;
    }
    if ($("#proBriefTodos")) {
      const items = (tel.open_tasks || []).slice(0, 4);
      $("#proBriefTodos").innerHTML = items.length
        ? items.map((t) => `<div class="flex items-center justify-between py-1 border-b border-dark-outline-variant"><span>• ${escapeHtml(t.title)}</span><span class="font-mono text-[10px] text-dark-primary">${escapeHtml(t.priority)}</span></div>`).join("")
        : `<div class="text-dark-on-surface-variant">All Boss tasks complete.</div>`;
    }
    if ($("#daemonCronTimeline")) {
      const jobs = tel.daemon_jobs || [];
      const rems = tel.pending_reminders || [];
      const rows = [
        ...jobs.map((j) => ({ title: j.name, time: (j.run_at || (j.interval_mins ? `Every ${j.interval_mins}m` : "always-on")).slice(0, 16), state: j.status })),
        ...rems.map((r) => ({ title: r.title, time: (r.remind_at || "").replace("T", " ").slice(11, 16), state: r.status })),
      ].slice(0, 5);
      $("#daemonCronTimeline").innerHTML = rows.length
        ? rows.map((r) => `<div class="flex items-center justify-between py-1.5 border-b border-dark-outline-variant"><span><span class="text-dark-primary font-mono mr-2">●</span>${escapeHtml(r.title)}</span><span class="font-mono text-[11px] text-dark-tertiary">${escapeHtml(r.time)} · ${escapeHtml(r.state)}</span></div>`).join("")
        : `<div>Background scheduler armed — add any reminder or cron task to watch live triggers.</div>`;
    }
  } catch (_) {}
}

async function captureScreenVision() {
  const btn = $("#captureVisionBtn");
  if (btn) btn.textContent = "Scanning...";
  try {
    const res = await api("/api/pro/screen-vision/capture", { method: "POST" });
    const img = $("#screenVisionPreviewImg");
    const ph = $("#screenVisionPlaceholder");
    if (img && res.screenshot_url) {
      img.src = res.screenshot_url;
      img.classList.remove("hidden");
      if (ph) ph.classList.add("hidden");
    }
    const box = $("#screenVisionFindings");
    if (box) {
      box.innerHTML = (res.findings || []).map((f) => `
        <div class="flex items-center justify-between px-2 py-1 rounded bg-dark-surface-container border border-dark-outline-variant">
          <span class="text-dark-primary">${escapeHtml(f.label)}</span>
          <span class="truncate">${escapeHtml(f.detail)}</span>
        </div>
      `).join("") || `<div>Screen captured cleanly.</div>`;
    }
    toast("Screen-Vision frame & workspace telemetry updated", "success");
  } catch (err) {
    toast(`Screen-Vision error: ${err.message}`, "error");
  } finally {
    if (btn) btn.textContent = "Snap & Scan";
  }
}

async function autofixScreenVision() {
  toast("Code Agent diagnosing workspace...", "info");
  try {
    const res = await api("/api/pro/screen-vision/autofix", { method: "POST" });
    appendMessageBubble("assistant", `Screen-Vision Code Agent:\n${res.output || "Diagnostics complete."}`, res.tool_events || [], res.model_used || "");
    toast("Code Agent diagnostics ready in Chatspace", "success");
  } catch (err) {
    toast(err.message, "error");
  }
}

function renderStudioDag(steps, stateList = []) {
  const box = $("#studioDagNodes");
  if (!box) return;
  box.innerHTML = (steps || []).map((st, idx) => {
    const nodeState = stateList[idx] || "ready";
    const cls = nodeState === "done" ? "done" : (nodeState === "running" ? "running" : (nodeState === "gate" ? "gate" : ""));
    const badgeColor = nodeState === "done" ? "text-success" : (nodeState === "running" ? "text-dark-primary" : "text-dark-on-surface-variant");
    return `
      <div class="dag-node ${cls} rounded bg-dark-surface-container border border-dark-outline-variant px-4 py-3 flex items-center justify-between gap-3">
        <div class="flex items-center gap-3">
          <span class="w-6 h-6 rounded-full bg-dark-surface-container-highest border border-dark-primary/50 grid place-items-center font-mono text-xs text-dark-primary">${idx + 1}</span>
          <div>
            <div class="font-headline text-sm font-bold text-dark-on-surface">${escapeHtml(st.label)}</div>
            <div class="font-mono text-[11px] text-dark-on-surface-variant">${escapeHtml(st.agent_id)} · ${escapeHtml(st.instruction)}</div>
          </div>
        </div>
        <span class="font-mono text-[11px] uppercase font-bold ${badgeColor}">${escapeHtml(nodeState)}</span>
      </div>
    `;
  }).join("");
}

let _lastStudioStepStates = [];

async function loadStudioView() {
  const steps = STUDIO_PRESETS[_activeStudioPreset] || [];
  renderStudioDag(steps, _lastStudioStepStates.length === steps.length ? _lastStudioStepStates : []);
  await refreshProTelemetry();
  try {
    const pending = await api("/api/approvals?status=pending");
    const box = $("#studioL3ApprovalsList");
    if (!box) return;
    if (!pending.length) {
      box.innerHTML = `<div class="text-xs text-dark-on-surface-variant">No blocked Level 3 actions awaiting approval.</div>`;
      return;
    }
    box.innerHTML = pending.map((item) => `
      <div class="rounded bg-dark-surface-container-lowest border border-dark-tertiary/60 p-2.5 flex flex-col gap-2">
        <div class="text-xs font-bold text-dark-on-surface">${escapeHtml(item.summary || item.description || item.tool_name)}</div>
        <div class="flex gap-2">
          <button type="button" class="studio-approve-btn flex-1 px-2.5 py-1 rounded bg-dark-primary-container text-dark-on-primary-container text-xs font-bold" data-id="${item.id}">✓ Approve (Level 3)</button>
          <button type="button" class="studio-reject-btn px-2.5 py-1 rounded bg-dark-surface-container-high border border-dark-outline-variant text-xs font-bold" data-id="${item.id}">✕ Reject</button>
        </div>
      </div>
    `).join("");
    $$(".studio-approve-btn").forEach((b) => b.addEventListener("click", async () => {
      await api(`/api/approvals/${b.dataset.id}/approve`, { method: "POST" });
      toast("Level 3 action approved", "success");
      loadStudioView();
      loadApprovals();
    }));
    $$(".studio-reject-btn").forEach((b) => b.addEventListener("click", async () => {
      await api(`/api/approvals/${b.dataset.id}/reject`, { method: "POST" });
      toast("Level 3 action rejected", "info");
      loadStudioView();
      loadApprovals();
    }));
  } catch (_) {}
}

async function runStudioPipeline() {
  const steps = STUDIO_PRESETS[_activeStudioPreset] || [];
  const statusEl = $("#studioPipeStatus");
  const outEl = $("#studioPipeOutput");
  if (statusEl) statusEl.textContent = "RUNNING...";
  renderStudioDag(steps, steps.map((_, i) => (i === 0 ? "running" : "pending")));
  try {
    const res = await api("/api/agents/pipeline", {
      method: "POST",
      body: JSON.stringify({
        steps: steps.map((s) => ({ agent_id: s.agent_id, instruction: s.instruction })),
      }),
    });
    renderStudioDag(steps, steps.map(() => "done"));
    _lastStudioStepStates = steps.map(() => "done");
    if (statusEl) {
      statusEl.textContent = `${res.pipeline_steps || steps.length}/${steps.length} PASSED`;
      statusEl.className = "font-mono text-xs font-bold text-success";
    }
    if (outEl) {
      outEl.textContent = (res.results || [])
        .map((r) => `[Step ${r.step} · ${r.agent_name || r.agent}] (${r.status})\n${r.output}`)
        .join("\n\n");
    }
    toast("Multi-Agent Workflow Pipeline completed", "success");
    refreshProTelemetry();
  } catch (err) {
    if (statusEl) statusEl.textContent = "FAILED";
    if (outEl) outEl.textContent = err.message;
    toast(err.message, "error");
  }
}

async function runStudioHarness() {
  const statusEl = $("#studioPipeStatus");
  const outEl = $("#studioPipeOutput");
  const btn = $("#runHarnessBtn");
  if (btn) btn.textContent = "🛡 Auditing Models...";
  if (statusEl) {
    statusEl.textContent = "HARNESS RUNNING...";
    statusEl.className = "font-mono text-xs text-dark-primary";
  }
  try {
    const res = await api("/api/pro/harness/run", {
      method: "POST",
      body: JSON.stringify({ include_live_llm: true }),
    });
    if (statusEl) {
      statusEl.textContent = `HARNESS ${res.passed}/${res.total} (${res.pass_rate}%)`;
      statusEl.className = `font-mono text-xs font-bold ${res.failed === 0 ? "text-success" : "text-dark-tertiary"}`;
    }
    if (outEl) {
      outEl.textContent = (res.checks || [])
        .map((c) => `${c.passed ? "[PASS]" : "[ISSUE]"} (${c.category}) ${c.name} [${c.latency_ms}ms] -> ${c.detail}`)
        .join("\n");
    }
    toast(`Harness completed: ${res.passed}/${res.total} passed`, res.failed === 0 ? "success" : "error");
  } catch (err) {
    if (statusEl) statusEl.textContent = "HARNESS ERROR";
    if (outEl) outEl.textContent = err.message;
    toast(err.message, "error");
  } finally {
    if (btn) btn.textContent = "🛡 Run Model Harness";
  }
}

function renderMemoryGraphSvg(graph) {
  const svg = $("#memoryGraphSvg");
  if (!svg) return;
  const nodes = graph.nodes || [];
  const edges = graph.edges || [];
  const W = 640;
  const H = 360;
  const cx = W / 2;
  const cy = H / 2;

  const coords = {};
  nodes.forEach((n, idx) => {
    if (idx === 0) {
      coords[n.id] = { x: cx, y: cy };
    } else {
      const ring = idx <= 6 ? 112 : 165;
      const angle = ((idx - 1) / Math.max(1, Math.min(nodes.length - 1, 8))) * Math.PI * 2 - Math.PI / 2;
      coords[n.id] = {
        x: Math.round(cx + Math.cos(angle) * (ring * 1.38)),
        y: Math.round(cy + Math.sin(angle) * (ring * 0.92)),
      };
    }
  });

  const edgeSvg = edges.map((e) => {
    const a = coords[e.source];
    const b = coords[e.target];
    if (!a || !b) return "";
    const mx = Math.round((a.x + b.x) / 2);
    const my = Math.round((a.y + b.y) / 2);
    return `
      <line x1="${a.x}" y1="${a.y}" x2="${b.x}" y2="${b.y}" stroke="#0055FF" stroke-opacity="0.45" stroke-width="1.6" />
      <rect x="${mx - 15}" y="${my - 8}" width="30" height="15" rx="4" fill="#051425" stroke="#434656" />
      <text x="${mx}" y="${my + 3}" text-anchor="middle" fill="#B6C4FF" font-size="9" font-family="Red Hat Mono, monospace">${e.weight}</text>
    `;
  }).join("");

  const nodeSvg = nodes.map((n) => {
    const p = coords[n.id];
    if (!p) return "";
    const stroke = n.kind === "project" || n.kind === "schedule" ? "#FFB77D" : "#0055FF";
    const r = n.kind === "project" ? 28 : 23;
    return `
      <g class="mem-graph-node" data-node-id="${escapeHtml(n.id)}" style="cursor:pointer;">
        <circle cx="${p.x}" cy="${p.y}" r="${r + 5}" fill="${stroke}" fill-opacity="0.14" />
        <circle cx="${p.x}" cy="${p.y}" r="${r}" fill="#0D1C2E" stroke="${stroke}" stroke-width="2" />
        <text x="${p.x}" y="${p.y + 3}" text-anchor="middle" fill="#D5E3FC" font-size="9.5" font-weight="700" font-family="PT Sans, sans-serif">${escapeHtml(n.label.slice(0, 14))}</text>
      </g>
    `;
  }).join("");

  svg.innerHTML = edgeSvg + nodeSvg;
  $$(".mem-graph-node").forEach((g) => {
    g.addEventListener("click", () => {
      const node = nodes.find((n) => n.id === g.dataset.nodeId);
      if (node && $("#memoryNodeDetail")) {
        $("#memoryNodeDetail").innerHTML = `<strong class="text-dark-primary">[${escapeHtml(node.kind.toUpperCase())} · ${escapeHtml(node.meta || "")}]</strong> ${escapeHtml(node.full || node.label)}`;
      }
    });
  });
}

async function loadMemoryMatrixView() {
  const q = ($("#memoryGraphSearch")?.value || "").trim();
  try {
    const [graph] = await Promise.all([
      api(`/api/pro/memory-graph?q=${encodeURIComponent(q)}`),
      refreshProTelemetry(),
      loadMemoryVaultList(),
      loadDocVault(),
    ]);
    renderMemoryGraphSvg(graph);
  } catch (err) {
    toast(err.message, "error");
  }
}

let activeMemoryKindFilter = "";

function renderAgentCommandCenter(agents, history) {
  const grid = $("#agentCommandCards");
  if (grid) {
    grid.innerHTML = (agents || []).map((a) => `
      <div class="holo-panel p-3.5 flex flex-col justify-between gap-2">
        <div class="flex items-center justify-between gap-2">
          <strong class="font-display text-sm text-dark-primary">${escapeHtml(a.name)}</strong>
          <span class="px-2 py-0.5 rounded-full bg-dark-surface-container-lowest border border-dark-outline-variant font-mono text-[10px] uppercase ${a.status === "stopped" ? "text-dark-tertiary" : "text-success"}">${escapeHtml(a.status)}</span>
        </div>
        <div class="text-[11px] text-dark-on-surface-variant">${escapeHtml(a.current_task || a.detail || "")}</div>
        <div class="progress-track"><div class="progress-fill" style="width:${Number(a.progress_pct || 100)}%"></div></div>
        <div class="font-mono text-[10px] text-dark-on-surface-variant">Tools: ${escapeHtml((a.preferred_tools || []).slice(0, 3).join(", "))}</div>
        <div class="flex items-center justify-between gap-1.5 pt-1">
          <span class="font-mono text-[10px] text-dark-on-surface-variant">Runs: ${a.dispatch_count || 0}</span>
          <div class="flex gap-1">
            <button type="button" class="px-2 py-0.5 rounded bg-dark-primary-container text-dark-on-primary-container text-[10px] font-bold" data-agent-retry="${escapeHtml(a.id)}">Retry</button>
            <button type="button" class="px-2 py-0.5 rounded bg-dark-surface-container-lowest border border-dark-outline-variant text-[10px]" data-agent-stop="${escapeHtml(a.id)}">Stop</button>
          </div>
        </div>
      </div>
    `).join("");

    $$("#agentCommandCards [data-agent-retry]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const res = await api(`/api/agents/${encodeURIComponent(btn.dataset.agentRetry)}/retry`, { method: "POST" });
        toast(`${res.agent_name || btn.dataset.agentRetry} completed`, "success");
        refreshProTelemetry();
      });
    });
    $$("#agentCommandCards [data-agent-stop]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        await api("/api/agents/stop", { method: "POST", body: JSON.stringify({ agent_id: btn.dataset.agentStop }) });
        toast(`Stopped ${btn.dataset.agentStop}`, "info");
        refreshProTelemetry();
      });
    });
  }
  const histEl = $("#agentExecHistory");
  if (histEl) {
    histEl.innerHTML = (history && history.length)
      ? history.slice(0, 8).map((h) => `<div class="py-1 border-b border-dark-outline-variant/60"><span class="text-dark-primary">[${escapeHtml(h.agent_name || h.agent)}]</span> ${escapeHtml(h.instruction || h.output || "")}</div>`).join("")
      : "No agent executions yet.";
  }
}

async function loadMonitorView() {
  try {
    const t = await api("/api/system/telemetry");
    const gpu = t.gpu || {};
    if ($("#monGpuName")) $("#monGpuName").textContent = gpu.name || "GPU Unavailable";
    if ($("#monGpuTempBadge")) $("#monGpuTempBadge").textContent = gpu.available ? `${gpu.temperature_c} °C` : "N/A";
    if ($("#monGpuUtil")) $("#monGpuUtil").textContent = gpu.available ? `${gpu.utilization_percent}%` : "--";
    if ($("#monGpuUtilBar")) $("#monGpuUtilBar").style.width = `${gpu.available ? gpu.utilization_percent : 0}%`;
    if ($("#monGpuVram")) $("#monGpuVram").textContent = gpu.available ? `${gpu.vram_used_mb} / ${gpu.vram_total_mb} MB` : "Not detected";
    if ($("#monGpuVramBar")) $("#monGpuVramBar").style.width = `${gpu.available ? gpu.vram_percent : 0}%`;

    const cpu = t.cpu || {};
    const ram = t.ram || {};
    const disk = t.storage || {};
    const net = t.network || {};
    const ai = t.ai_engine || {};
    if ($("#monCpuCoresBadge")) $("#monCpuCoresBadge").textContent = `${cpu.cores_logical || 0} threads`;
    if ($("#monCpuUtil")) $("#monCpuUtil").textContent = `${cpu.percent ?? "--"}%`;
    if ($("#monCpuBar")) $("#monCpuBar").style.width = `${cpu.percent || 0}%`;
    if ($("#monRamText")) $("#monRamText").textContent = `${ram.used_gb} / ${ram.total_gb} GB (${ram.percent}%)`;
    if ($("#monRamBar")) $("#monRamBar").style.width = `${ram.percent || 0}%`;
    if ($("#monDiskText")) $("#monDiskText").textContent = `${disk.used_gb} / ${disk.total_gb} GB (${disk.free_gb} GB free)`;
    if ($("#monDiskBar")) $("#monDiskBar").style.width = `${disk.percent || 0}%`;
    if ($("#monNetRates")) $("#monNetRates").textContent = `${net.upload_kbps || 0} / ${net.download_kbps || 0} KB/s`;
    if ($("#monAiModel")) $("#monAiModel").textContent = ai.active_model || "qwen2.5:7b";
    if ($("#monAiStatusBadge")) {
      $("#monAiStatusBadge").textContent = ai.ollama_connected ? `OLLAMA (${ai.models_count})` : "LOCAL FALLBACK";
    }

    const mm = await api("/api/monitoring/models").catch(() => null);
    if (mm) {
      if ($("#mmHealthBadge")) $("#mmHealthBadge").textContent = mm.health_state || "HEALTHY";
      if ($("#mmAvgTps")) $("#mmAvgTps").textContent = `${mm.avg_tokens_per_sec ?? 0} tok/s`;
      if ($("#mmP50")) $("#mmP50").textContent = `${mm.p50_latency_ms ?? 0} ms`;
      if ($("#mmP95")) $("#mmP95").textContent = `${mm.p95_latency_ms ?? 0} ms`;
      if ($("#mmErrTotal")) $("#mmErrTotal").textContent = `${mm.error_rate_pct ?? 0}% / ${mm.total_calls ?? 0}`;
      const box = $("#mmModelBreakdown");
      if (box) {
        const resTags = (mm.resident_models || []).map((rm) => `<div class="p-2 rounded bg-dark-surface-container-lowest border border-success/40 flex justify-between"><span>VRAM: ${escapeHtml(rm.name)}</span><strong class="text-success">${rm.size_vram_mb || rm.size_mb} MB</strong></div>`).join("");
        const modRows = (mm.by_model || []).map((m) => `<div class="p-2 rounded bg-dark-surface-container-lowest border border-dark-outline-variant flex justify-between"><span>${escapeHtml(m.model)} (${m.calls}x)</span><span class="text-dark-primary">${m.avg_tok_per_sec} tok/s · ${m.avg_latency_ms}ms</span></div>`).join("");
        box.innerHTML = resTags + modRows || "Run any chat or eval to record real LLM inference speed metrics.";
      }
    }
  } catch (err) {
    toast(err.message, "error");
  }
}

async function loadDevStudioView() {
  try {
    const data = await api("/api/github/repos");
    if ($("#devGithubAuthBadge")) {
      $("#devGithubAuthBadge").textContent = data.github_authenticated ? "GITHUB API + LOCAL GIT" : "LOCAL GIT WORKSPACE";
    }
    if ($("#devStudioRepos")) {
      $("#devStudioRepos").innerHTML = (data.repos || []).map((r) => `
        <div class="p-2.5 rounded bg-dark-surface-container-lowest border border-dark-outline-variant flex items-center justify-between gap-2">
          <div>
            <strong class="text-dark-primary">${escapeHtml(r.name)}</strong>
            <div class="font-mono text-[10px] text-dark-on-surface-variant">${escapeHtml(r.source)} · branch ${escapeHtml(r.branch || "main")}</div>
          </div>
          <span class="px-2 py-0.5 rounded bg-dark-surface-container border border-dark-outline-variant font-mono text-[10px]">${escapeHtml(String(r.changed_files ?? r.open_issues ?? r.status ?? "ready"))}</span>
        </div>
      `).join("") || "No repositories found.";
    }
  } catch (_) {}
}

async function loadMemoryVaultList() {
  const box = $("#memoryVaultList");
  if (!box) return;
  const rows = await api("/api/memories?limit=50");
  const filtered = activeMemoryKindFilter ? rows.filter((m) => m.kind === activeMemoryKindFilter) : rows;
  box.innerHTML = filtered.map((m) => `
    <div class="p-3 rounded bg-dark-surface-container-lowest border border-dark-outline-variant flex flex-col justify-between gap-2">
      <div class="flex items-center justify-between gap-2 font-mono text-[10px]">
        <span class="px-2 py-0.5 rounded bg-dark-surface-container border border-dark-outline-variant text-dark-primary uppercase">${escapeHtml(m.kind || "note")}</span>
        <span class="text-dark-on-surface-variant">#${m.id}</span>
      </div>
      <div class="text-xs text-dark-on-surface">${escapeHtml(m.content)}</div>
      <div class="flex items-center justify-end gap-1.5 pt-1">
        <button type="button" class="px-2 py-0.5 rounded bg-dark-surface-container border border-dark-outline-variant text-[10px]" data-mem-edit="${m.id}">Edit</button>
        <button type="button" class="px-2 py-0.5 rounded bg-dark-surface-container border border-dark-outline-variant text-[10px] text-dark-error" data-mem-del="${m.id}">Delete</button>
      </div>
    </div>
  `).join("") || `<div class="text-xs text-dark-on-surface-variant">No memories in this category yet.</div>`;

  $$("#memoryVaultList [data-mem-edit]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const id = btn.dataset.memEdit;
      const cur = filtered.find((x) => String(x.id) === id);
      const next = window.prompt("Update stored memory:", cur?.content || "");
      if (!next || !next.trim()) return;
      await api(`/api/memories/${id}`, { method: "PATCH", body: JSON.stringify({ content: next.trim() }) });
      toast("Memory updated & re-indexed", "success");
      loadMemoryMatrixView();
    });
  });

  $$("#memoryVaultList [data-mem-del]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      await api(`/api/memories/${btn.dataset.memDel}`, { method: "DELETE" });
      toast("Memory deleted", "info");
      loadMemoryMatrixView();
    });
  });
}

async function loadLifeFinanceDashboard() {
  try {
    const [fin, rems, mails] = await Promise.all([
      api("/api/finance/summary"),
      api("/api/reminders?status=pending"),
      api("/api/google/emails").catch(() => ({ emails: [] })),
    ]);
    if ($("#finIncomeVal")) $("#finIncomeVal").textContent = `₹${Number(fin.total_income || 0).toFixed(0)}`;
    if ($("#finExpenseVal")) $("#finExpenseVal").textContent = `₹${Number(fin.total_expense || 0).toFixed(0)}`;
    if ($("#finNetVal")) $("#finNetVal").textContent = `₹${Number(fin.net_balance || 0).toFixed(0)}`;

    const catBox = $("#financeCategoryBars");
    if (catBox) {
      const entries = Object.entries(fin.by_category || {});
      const maxVal = Math.max(1, ...entries.map(([, v]) => Number(v)));
      catBox.innerHTML = entries.map(([cat, val]) => {
        const w = Math.round((Number(val) / maxVal) * 100);
        return `
          <div class="flex items-center gap-2 font-mono text-[11px]">
            <span class="w-28 truncate text-dark-on-surface-variant">${escapeHtml(cat)}</span>
            <div class="flex-1 progress-track"><div class="progress-fill" style="width:${w}%"></div></div>
            <span class="w-16 text-right text-dark-on-surface">₹${Number(val).toFixed(0)}</span>
          </div>
        `;
      }).join("") + (fin.alerts || []).map((al) => `<div class="text-dark-tertiary font-mono text-[11px]">Budget Alert: ${escapeHtml(al)}</div>`).join("");
    }

    if ($("#financeTxList")) {
      $("#financeTxList").innerHTML = (fin.recent_transactions || []).slice(0, 8).map((tx) => `
        <div class="flex items-center justify-between py-1 border-b border-dark-outline-variant/60">
          <div>
            <strong>${escapeHtml(tx.description)}</strong>
            <span class="font-mono text-[10px] text-dark-primary ml-1">[${escapeHtml(tx.category)}]</span>
          </div>
          <div class="flex items-center gap-2 font-mono">
            <span class="${tx.kind === "income" ? "text-success" : "text-dark-tertiary"}">${tx.kind === "income" ? "+" : "-"}₹${Number(tx.amount).toFixed(0)}</span>
            <button type="button" class="text-dark-on-surface-variant hover:text-dark-error" data-del-tx="${tx.id}">✕</button>
          </div>
        </div>
      `).join("") || `<div class="text-dark-on-surface-variant">No transactions logged yet.</div>`;
      $$("#financeTxList [data-del-tx]").forEach((b) => {
        b.addEventListener("click", async () => {
          await api(`/api/finance/transactions/${b.dataset.delTx}`, { method: "DELETE" });
          loadLifeFinanceDashboard();
        });
      });
    }

    if ($("#lifeCalendarList")) {
      $("#lifeCalendarList").innerHTML = (Array.isArray(rems) && rems.length)
        ? rems.slice(0, 6).map((r) => `<div class="flex justify-between py-1 border-b border-dark-outline-variant/50"><span>${escapeHtml(r.title)}</span><span class="font-mono text-dark-primary">${escapeHtml(String(r.remind_at || "").slice(11, 16))}</span></div>`).join("")
        : "No upcoming reminders.";
    }
    if ($("#lifeEmailList")) {
      const list = mails.emails || [];
      $("#lifeEmailList").innerHTML = list.length
        ? list.slice(0, 5).map((e) => `<div class="py-1 border-b border-dark-outline-variant/50"><strong class="text-dark-on-surface">${escapeHtml(e.subject || "Email")}</strong><div class="truncate text-[10px]">${escapeHtml(e.from || "")}</div></div>`).join("")
        : "No synced emails (link Gmail in Settings).";
    }
    await loadMoneyBasics();
  } catch (_) {}
}

async function loadMoneyBasics() {
  const out = $("#moneyBasicsSummary");
  if (!out) return;
  try {
    const inc = Number($("#mbIncomeInput")?.value || 60000);
    const sip = Number($("#mbSipInput")?.value || 5000);
    const mb = await api(`/api/finance/money-basics?monthly_income=${inc}&sip_monthly=${sip}&years=5`);
    const r = mb.rule_50_30_20;
    const ef = mb.emergency_fund;
    const sp = mb.sip_projection;
    out.innerHTML = `
      <div>50% Needs: <strong class="text-dark-primary">₹${r.needs.target.toFixed(0)}</strong> · 30% Wants: <strong class="text-violet">₹${r.wants.target.toFixed(0)}</strong> · 20% Save: <strong class="text-success">₹${r.savings.target.toFixed(0)}</strong></div>
      <div class="mt-1">6M Emergency Target: <strong>₹${ef.target_6m.toFixed(0)}</strong> (${ef.runway_months}m runway) · 5Y SIP @12%: <strong class="text-success">₹${sp.future_value.toFixed(0)}</strong></div>
    `;
  } catch (_) {}
}

function bindHolographicModules() {
  $$(".holo-shortcut-btn[data-jump]").forEach((btn) => {
    btn.addEventListener("click", () => switchView(btn.dataset.jump));
  });
  $("#stopAllAgentsBtn")?.addEventListener("click", async () => {
    await api("/api/agents/stop", { method: "POST", body: JSON.stringify({ agent_id: "all" }) });
    toast("All specialist agents stopped", "info");
    refreshProTelemetry();
  });
  $("#refreshMonitorBtn")?.addEventListener("click", loadMonitorView);
  $("#refreshGithubReposBtn")?.addEventListener("click", loadDevStudioView);
  $("#lifeRefreshBtn")?.addEventListener("click", loadLifeFinanceDashboard);

  $("#devStudioCmdForm")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const cmd = ($("#devStudioCmdInput")?.value || "").trim();
    if (!cmd) return;
    $("#devStudioOutput").textContent = "Executing via Code Agent...";
    const res = await api("/api/agents/dispatch", { method: "POST", body: JSON.stringify({ agent_id: "code_agent", instruction: cmd }) });
    $("#devStudioOutput").textContent = res.output || JSON.stringify(res, null, 2);
  });

  $("#devResearchForm")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const topic = ($("#devResearchTopic")?.value || "").trim();
    if (!topic) return;
    $("#devResearchOutput").textContent = "Researching & synthesizing report...";
    const res = await api("/api/github/research-report", {
      method: "POST",
      body: JSON.stringify({ topic, save_memory: Boolean($("#devResearchSaveMem")?.checked) }),
    });
    $("#devResearchOutput").textContent = res.report || "Done.";
    toast("Research report ready", "success");
  });

  $$("#memoryCategoryTabs [data-mem-kind]").forEach((btn) => {
    btn.addEventListener("click", () => {
      $$("#memoryCategoryTabs [data-mem-kind]").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      activeMemoryKindFilter = btn.dataset.memKind || "";
      loadMemoryVaultList();
    });
  });

  $("#addMemoryQuickBtn")?.addEventListener("click", async () => {
    const content = window.prompt("Save personal fact, preference, or technical note:");
    if (!content || !content.trim()) return;
    await api("/api/memories", {
      method: "POST",
      body: JSON.stringify({ content: content.trim(), kind: activeMemoryKindFilter || "fact" }),
    });
    toast("Memory stored cleanly", "success");
    loadMemoryMatrixView();
  });

  $("#exportMemoryBtn")?.addEventListener("click", async () => {
    const data = await api("/api/memories/export");
    const blob = new Blob([JSON.stringify(data, null, 2)], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = "sara_personal_memories.json";
    a.click();
    URL.revokeObjectURL(url);
    toast(`Exported ${data.count} memories`, "success");
  });

  $("#financeTxForm")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    await api("/api/finance/transactions", {
      method: "POST",
      body: JSON.stringify({
        kind: $("#finTxKind").value,
        amount: Number($("#finTxAmount").value),
        description: $("#finTxDesc").value.trim(),
      }),
    });
    $("#finTxAmount").value = "";
    $("#finTxDesc").value = "";
    toast("Transaction logged & auto-categorized", "success");
    loadLifeFinanceDashboard();
  });

  $("#financeBudgetForm")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const lim = Number($("#finBudgetLimit").value || 0);
    if (lim <= 0) return;
    await api("/api/finance/budgets", {
      method: "POST",
      body: JSON.stringify({ category: $("#finBudgetCat").value, monthly_limit: lim }),
    });
    $("#finBudgetLimit").value = "";
    toast("Monthly budget saved", "success");
    loadLifeFinanceDashboard();
  });

  $("#financeImportCsvBtn")?.addEventListener("click", async () => {
    const sample = "date,description,amount,kind\n2026-12-20,Coffee & Breakfast,250,expense\n2026-12-21,Freelance Client Payment,25000,income";
    const csvText = window.prompt("Paste CSV rows (header: date,description,amount,kind):", sample);
    if (!csvText || !csvText.trim()) return;
    const res = await api("/api/finance/import-csv", { method: "POST", body: JSON.stringify({ csv_text: csvText }) });
    toast(`Imported ${res.imported_count} transaction(s)`, "success");
    loadLifeFinanceDashboard();
  });
}

bindHolographicModules();

let planeCategoryFilter = "";

async function loadPlaneHub() {
  const listEl = $("#planeWorksList");
  const filterEl = $("#planeCategoryFilter");
  const badgeEl = $("#planeStatusBadge");
  try {
    const q = planeCategoryFilter ? `?category=${encodeURIComponent(planeCategoryFilter)}` : "";
    const [st, works] = await Promise.all([
      api("/api/plane/status"),
      api(`/api/plane/works${q}`),
    ]);
    if (badgeEl) {
      badgeEl.textContent = st.connected
        ? `PLANE LIVE · ${st.workspace_slug || "SYNCED"} (${st.total_works || 0})`
        : `LOCAL CLONE · ${st.total_works || 0} WORKS`;
    }
    if ($("#planeBaseUrlInput") && !$("#planeBaseUrlInput").value) $("#planeBaseUrlInput").value = st.base_url || "https://api.plane.so";
    if ($("#planeWorkspaceSlugInput") && !$("#planeWorkspaceSlugInput").value) $("#planeWorkspaceSlugInput").value = st.workspace_slug || "";
    if ($("#planeProjectIdInput") && !$("#planeProjectIdInput").value) $("#planeProjectIdInput").value = st.project_id || "";
    if ($("#planeConfigStatus")) {
      $("#planeConfigStatus").textContent = st.connected
        ? `Connected (${st.workspace_slug}) · API key ${st.has_api_key ? "saved" : "missing"}`
        : "Offline Local Clone mode active (enter Workspace Slug, Project UUID & API Key to sync remote Plane)";
    }

    if (filterEl) {
      const counts = st.counts_by_category || {};
      const cats = st.categories || Object.keys(counts);
      filterEl.innerHTML = [
        `<button type="button" class="pill-filter ${!planeCategoryFilter ? "active" : ""} px-2.5 py-1 rounded-full bg-dark-surface-container border border-dark-outline-variant text-[11px] font-bold" data-plane-cat="">All (${st.total_works || 0})</button>`,
        ...cats.map((c) => `<button type="button" class="pill-filter ${planeCategoryFilter === c ? "active" : ""} px-2.5 py-1 rounded-full bg-dark-surface-container border border-dark-outline-variant text-[11px] font-bold" data-plane-cat="${escapeHtml(c)}">${escapeHtml(c)} (${counts[c] || 0})</button>`),
      ].join("");
      $$("#planeCategoryFilter button[data-plane-cat]").forEach((btn) => {
        btn.addEventListener("click", () => {
          planeCategoryFilter = btn.dataset.planeCat || "";
          loadPlaneHub();
        });
      });
    }

    if (listEl) {
      const states = st.states || ["backlog", "todo", "in_progress", "done"];
      const cats = st.categories || [];
      listEl.innerHTML = (Array.isArray(works) && works.length)
        ? works.map((w) => `
          <div class="task-row">
            <div class="task-left">
              <div>
                <div class="task-title"><strong class="font-mono text-dark-primary">${escapeHtml(w.sequence_id || "SARA")}</strong> ${escapeHtml(w.title)}</div>
                <div class="muted" style="font-size:11.5px;">Category: <strong>${escapeHtml(w.category)}</strong> · Source: ${escapeHtml(w.source || "local")}</div>
              </div>
            </div>
            <div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;">
              <span class="badge prio-${escapeHtml(w.priority || "medium")}">${escapeHtml(w.priority || "medium")}</span>
              <select class="input-select" style="padding:3px 6px;font-size:11px;" data-plane-cat-sel="${w.id}">
                ${cats.map((c) => `<option value="${escapeHtml(c)}" ${w.category === c ? "selected" : ""}>${escapeHtml(c)}</option>`).join("")}
              </select>
              <select class="input-select" style="padding:3px 6px;font-size:11px;" data-plane-state-sel="${w.id}">
                ${states.map((sv) => `<option value="${escapeHtml(sv)}" ${w.state === sv ? "selected" : ""}>${escapeHtml(sv.replace("_", " "))}</option>`).join("")}
              </select>
            </div>
          </div>
        `).join("")
        : `<div class="muted text-xs">No categorized Plane works yet. Add one above or click Auto-Categorize to import existing tasks.</div>`;

      $$("#planeWorksList select[data-plane-cat-sel]").forEach((sel) => {
        sel.addEventListener("change", async () => {
          await api(`/api/plane/works/${sel.dataset.planeCatSel}`, {
            method: "PATCH",
            body: JSON.stringify({ category: sel.value }),
          });
          toast(`Re-categorized to ${sel.value}`, "success");
          loadPlaneHub();
        });
      });

      $$("#planeWorksList select[data-plane-state-sel]").forEach((sel) => {
        sel.addEventListener("change", async () => {
          await api(`/api/plane/works/${sel.dataset.planeStateSel}`, {
            method: "PATCH",
            body: JSON.stringify({ state: sel.value }),
          });
          toast(`Work state: ${sel.value.replace("_", " ")}`, "success");
          loadPlaneHub();
        });
      });
    }
  } catch (_) {}
}

function bindPlaneEvents() {
  $("#planeWorkForm")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const title = ($("#planeWorkTitleInput")?.value || "").trim();
    if (!title) return;
    const priority = $("#planeWorkPrioritySelect")?.value || "medium";
    const created = await api("/api/plane/works", {
      method: "POST",
      body: JSON.stringify({ title, priority }),
    });
    $("#planeWorkTitleInput").value = "";
    toast(`Created ${created.sequence_id} -> [${created.category}]`, "success");
    loadPlaneHub();
  });

  $("#planeCategorizeBtn")?.addEventListener("click", async () => {
    const res = await api("/api/plane/categorize", { method: "POST" });
    toast(`Categorized ${res.recategorized || 0} works (+${res.imported || 0} imported)`, "success");
    loadPlaneHub();
  });

  $("#planeSyncBtn")?.addEventListener("click", async () => {
    const res = await api("/api/plane/sync", { method: "POST" });
    toast(`Plane Sync (${res.mode}): ${res.message || "Done"}`, res.ok ? "success" : "error");
    loadPlaneHub();
  });

  $("#planeConfigForm")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const payload = {
      plane_base_url: ($("#planeBaseUrlInput")?.value || "").trim() || "https://api.plane.so",
      plane_workspace_slug: ($("#planeWorkspaceSlugInput")?.value || "").trim(),
      plane_project_id: ($("#planeProjectIdInput")?.value || "").trim(),
      plane_api_key: ($("#planeApiKeyInput")?.value || "").trim(),
    };
    await api("/api/plane/config", { method: "POST", body: JSON.stringify(payload) });
    const syncRes = await api("/api/plane/sync", { method: "POST" });
    toast(`Plane config saved (${syncRes.mode})`, "success");
    loadPlaneHub();
  });
}

async function loadStorageAndBackups() {
  const sumEl = $("#storageGuardSummary");
  const brEl = $("#storageBreakdownList");
  const bkEl = $("#backupSnapshotsList");
  if (!sumEl && !bkEl) return;
  try {
    const [st, bk, vt, tr, va, lm] = await Promise.all([
      api("/api/system/storage"),
      api("/api/system/backups"),
      api("/api/voice/engine-status").catch(() => null),
      api("/api/pro/tray-status").catch(() => null),
      api("/api/voice/analytics").catch(() => null),
      api("/api/system/memory-optimize").catch(() => null),
    ]);
    if ($("#voiceAnalyticsBox") && va) {
      $("#voiceAnalyticsBox").textContent = `${va.trained_count} phrases · ${va.total_fast_hits} hits · avg ${va.avg_fast_latency_ms}ms`;
    }
    if ($("#voiceTrainedList") && va && Array.isArray(va.commands)) {
      $("#voiceTrainedList").innerHTML = va.commands.slice(0, 10).map((c) => `
        <span class="px-2 py-0.5 rounded bg-dark-surface-container-lowest border border-dark-outline-variant text-dark-primary">&quot;${escapeHtml(c.phrase)}&quot; (${c.hit_count})</span>
      `).join("");
    }
    if ($("#lowMemStatusBox") && lm) {
      $("#lowMemStatusBox").textContent = `RSS: ${lm.process_rss_mb} MB · KeepAlive: ${lm.ollama_keep_alive}`;
    }
    if ($("#voiceCudaBadge") && vt) {
      $("#voiceCudaBadge").textContent = vt.cuda_available
        ? `STT: RTX CUDA (${vt.cuda_devices} GPU · ${vt.whisper_device})`
        : `STT: CPU (${vt.whisper_device} ${vt.compute_type})`;
    }
    if ($("#hotkeyTrayBadge") && tr) {
      $("#hotkeyTrayBadge").textContent = tr.tray_script_ready ? `Hotkey: ${tr.hotkey} Shell Ready` : "Hotkey Ready";
    }
    if (sumEl) {
      const badge = st.within_budget ? "WITHIN 10 GB BUDGET" : "OVER 10 GB CAP";
      sumEl.innerHTML = `<strong class="${st.within_budget ? "text-success" : "text-dark-tertiary"}">${badge}</strong> · Active AI Stack: <strong>${st.active_stack_gb} GB</strong> / ${st.budget_gb} GB (${st.usage_pct}%) · Backups: ${st.backups_mb} MB`;
    }
    if (brEl) {
      const rows = (st.breakdown || []).map((b) => `
        <div class="p-2 rounded bg-dark-surface-container-lowest border border-dark-outline-variant flex items-center justify-between">
          <span>${escapeHtml(b.label)}</span>
          <strong class="font-mono text-dark-primary">${Number(b.mb).toFixed(1)} MB</strong>
        </div>
      `).join("");
      const recs = (st.recommendations || []).map((r) => `<div class="md:col-span-2 text-dark-on-surface-variant">• ${escapeHtml(r)}</div>`).join("");
      brEl.innerHTML = rows + recs;
    }
    if (bkEl) {
      const list = bk.backups || [];
      bkEl.innerHTML = list.length
        ? list.slice(0, 7).map((item) => `
          <div class="flex items-center justify-between gap-2 p-2 rounded bg-dark-surface-container-lowest border border-dark-outline-variant">
            <span class="font-mono">${escapeHtml(item.filename)} · ${item.size_kb} KB</span>
            <button type="button" class="px-2.5 py-0.5 rounded bg-dark-surface-container-high border border-dark-outline-variant text-[11px] font-bold hover:border-dark-primary" data-restore-backup="${escapeHtml(item.filename)}">Restore</button>
          </div>
        `).join("")
        : "No snapshots yet — click + Backup Now (auto-runs every 24h).";
      $$("#backupSnapshotsList [data-restore-backup]").forEach((btn) => {
        btn.addEventListener("click", async () => {
          const fname = btn.dataset.restoreBackup;
          if (!window.confirm(`Restore personal data from ${fname}?`)) return;
          await api(fname.endsWith(".saraenc") ? "/api/system/backup/decrypt-restore" : "/api/system/backup/restore", {
            method: "POST",
            body: JSON.stringify({ filename: fname }),
          });
          toast(`Restored ${fname}`, "success");
          await Promise.all([refreshHealth(), loadProjectsAndTasks(), loadSettings()]);
        });
      });
    }
  } catch (_) {}
}

async function loadDocVault() {
  const box = $("#docVaultList");
  if (!box) return;
  try {
    const docs = await api("/api/docs");
    box.innerHTML = (Array.isArray(docs) && docs.length)
      ? docs.map((d) => `
        <div class="p-2.5 rounded bg-dark-surface-container-lowest border border-dark-outline-variant flex items-center justify-between gap-2">
          <div class="min-w-0">
            <strong class="text-dark-primary block truncate">${escapeHtml(d.title)}</strong>
            <span class="font-mono text-[10px] text-dark-on-surface-variant">${escapeHtml(d.file_type)} · ${d.chunk_count} chunks</span>
          </div>
          <button type="button" class="text-dark-error text-xs px-1.5" data-del-doc="${d.id}">✕</button>
        </div>
      `).join("")
      : `<div class="md:col-span-3 text-dark-on-surface-variant">No local docs or PDFs indexed yet.</div>`;
    $$("#docVaultList [data-del-doc]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        await api(`/api/docs/${btn.dataset.delDoc}`, { method: "DELETE" });
        loadDocVault();
      });
    });
  } catch (_) {}
}

async function runDeepCacheSweepUi() {
  const statusEl = $("#deepSweepStatus");
  if (statusEl) statusEl.textContent = "Sweeping junk, logs, idle voice & Ollama VRAM...";
  try {
    const res = await api("/api/system/cache-sweep", { method: "POST", body: JSON.stringify({ evict_ollama: true, clean_logs: true }) });
    const bloatEl = $("#bloatAlertsBox");
    if (bloatEl) {
      const alerts = res.bloat_alerts || [];
      bloatEl.innerHTML = alerts.length
        ? alerts.map((a) => `
          <div class="p-2 rounded bg-dark-surface-container-lowest border border-dark-tertiary/40 flex items-center justify-between gap-2">
            <span class="truncate text-dark-on-surface">${escapeHtml(a.label)}</span>
            <strong class="font-mono text-dark-tertiary shrink-0">${a.mb} MB</strong>
          </div>
        `).join("")
        : `<div class="md:col-span-3 text-success font-mono">Zero bloated cache folders detected.</div>`;
    }
    const rssAfter = res.memory_trim?.after_rss_mb ?? "--";
    if (statusEl) {
      statusEl.textContent = `Reclaimed ${res.reclaimed_mb} MB · Logs: ${res.rotated_logs} · Shots: ${res.deleted_screenshots} · RSS: ${rssAfter} MB`;
    }
    toast(`Deep Sweep complete: reclaimed ${res.reclaimed_mb} MB (RSS ${rssAfter} MB)`, "success");
    await Promise.all([loadStorageAndBackups(), loadWakeStatus()]);
    return res;
  } catch (err) {
    if (statusEl) statusEl.textContent = `Sweep error: ${err.message}`;
    toast(`Sweep failed: ${err.message}`, "error");
    return null;
  }
}

function bindStorageBackupEvents() {
  $("#deepSweepBtn")?.addEventListener("click", runDeepCacheSweepUi);
  $("#clearBrowserCacheBtn")?.addEventListener("click", () => {
    localStorage.removeItem("sara_mobile_cache_v1");
    sessionStorage.clear();
    toast("Browser UI cache cleared cleanly (theme prefs kept)", "success");
  });
  $("#createBackupBtn")?.addEventListener("click", async () => {
    const res = await api("/api/system/backup", { method: "POST", body: JSON.stringify({ keep_latest: 7, reason: "manual" }) });
    toast(`Safe backup saved: ${res.filename} (${res.size_kb} KB)`, "success");
    loadStorageAndBackups();
  });

  $("#createEncBackupBtn")?.addEventListener("click", async () => {
    const pass = window.prompt("Optional encryption passphrase (leave blank to use hardware Windows DPAPI key):", "");
    if (pass === null) return;
    const res = await api("/api/system/backup/encrypted", {
      method: "POST",
      body: JSON.stringify({ passphrase: pass.trim() || null, keep_latest: 7 }),
    });
    toast(`Encrypted Vault saved: ${res.filename} (${res.cipher})`, "success");
    loadStorageAndBackups();
  });

  $("#backupSyncDirForm")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const dir = ($("#backupSyncDirInput")?.value || "").trim();
    await api("/api/system/backup/sync-dir", { method: "POST", body: JSON.stringify({ backup_sync_dir: dir }) });
    toast(dir ? `Sync folder active: ${dir}` : "Cleared external sync folder", "success");
  });

  $("#pruneStorageBtn")?.addEventListener("click", async () => {
    const res = await api("/api/system/storage/prune", { method: "POST", body: JSON.stringify({ keep_backups: 7, max_screenshot_days: 7 }) });
    toast(`Pruned ${res.deleted_screenshots} old shots · Compacted DB`, "success");
    loadStorageAndBackups();
  });

  $("#lowMemOptimizeBtn")?.addEventListener("click", async () => {
    const res = await api("/api/system/memory-optimize", { method: "POST", body: JSON.stringify({ enabled: true, eco_mic: true }) });
    toast(`Eco-Mic + RAM trimmed: ${res.before_rss_mb} MB -> ${res.after_rss_mb} MB (reclaimed ${res.reclaimed_mb} MB)`, "success");
    await Promise.all([loadStorageAndBackups(), loadWakeStatus()]);
  });

  $("#vtSaveBtn")?.addEventListener("click", async () => {
    const phrase = ($("#vtPhraseInput")?.value || "").trim();
    const reply = ($("#vtReplyInput")?.value || "").trim();
    if (!phrase || !reply) {
      toast("Enter both phrase and trained reply", "error");
      return;
    }
    const saved = await api("/api/voice/train-command", {
      method: "POST",
      body: JSON.stringify({ phrase, reply_template: reply }),
    });
    $("#vtPhraseInput").value = "";
    $("#vtReplyInput").value = "";
    toast(`Trained '${saved.phrase}' (${saved.intent})`, "success");
    loadStorageAndBackups();
  });

  $("#docUploadForm")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const file = $("#docFileInput")?.files?.[0];
    if (!file) return;
    const fd = new FormData();
    fd.append("file", file);
    fd.append("title", file.name);
    const res = await fetch("/api/docs/upload", { method: "POST", body: fd });
    if (!res.ok) {
      toast("Failed to index file", "error");
      return;
    }
    const d = await res.json();
    $("#docFileInput").value = "";
    toast(`Indexed ${d.filename} (${d.chunk_count} chunks)`, "success");
    loadDocVault();
  });

  $("#docSearchForm")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const q = ($("#docSearchInput")?.value || "").trim();
    if (!q) return;
    const res = await api(`/api/docs/search?q=${encodeURIComponent(q)}&limit=5`);
    const out = $("#docSearchResults");
    if (out) {
      out.innerHTML = (res.results || []).length
        ? res.results.map((r) => `<div class="p-2 rounded bg-dark-surface-container-lowest border border-dark-outline-variant"><strong class="text-dark-primary">${escapeHtml(r.filename)}</strong> (${r.score}): ${escapeHtml(r.excerpt)}</div>`).join("")
        : `<div class="text-dark-on-surface-variant">No matching chunks found.</div>`;
    }
  });
}

async function refreshMk6Kpis() {
  try {
    const [sec, mcp, mm, ev] = await Promise.all([
      api("/api/security/llm-review").catch(() => null),
      api("/api/mcp/info").catch(() => null),
      api("/api/monitoring/models").catch(() => null),
      api("/api/eval/history?limit=1").catch(() => null),
    ]);
    if (sec && $("#kpiSecVal")) $("#kpiSecVal").textContent = `Grade ${sec.grade}`;
    if (mcp && $("#kpiMcpVal")) $("#kpiMcpVal").textContent = `${mcp.exposed_tools_count} Tools`;
    if (mm && $("#kpiTokVal")) {
      $("#kpiTokVal").textContent = `${mm.avg_tokens_per_sec ?? 0} tok/s`;
      if ($("#kpiLatencyVal")) $("#kpiLatencyVal").textContent = `p50 ${mm.p50_latency_ms ?? 0} ms`;
    }
    const latest = ev?.latest || (ev?.history || [])[0];
    if (latest && $("#kpiEvalVal")) $("#kpiEvalVal").textContent = `${latest.pass_rate}%`;
  } catch (_) {}
}

let _cachedMcpConfig = "";

async function loadPillarsView() {
  try {
    const [sec, mcp, ev] = await Promise.all([
      api("/api/security/llm-review"),
      api("/api/mcp/info"),
      api("/api/eval/history?limit=5"),
    ]);
    if ($("#secReviewGradeBadge")) $("#secReviewGradeBadge").textContent = `Grade ${sec.grade} (${sec.passed}/${sec.total})`;
    if ($("#secReviewList")) {
      $("#secReviewList").innerHTML = (sec.checks || []).map((c) => `
        <div class="flex items-center justify-between gap-2 p-2 rounded bg-dark-surface-container-lowest border border-dark-outline-variant">
          <span class="truncate">${escapeHtml(c.name)}</span>
          <span class="font-mono text-[11px] shrink-0 ${c.passed ? "text-success" : "text-dark-error"}">${c.passed ? "PASS" : "FAIL"}</span>
        </div>
      `).join("");
    }

    if ($("#mcpStatusBadge")) $("#mcpStatusBadge").textContent = `${mcp.exposed_tools_count} SAFE TOOLS`;
    if ($("#mcpToolsGrid")) {
      $("#mcpToolsGrid").innerHTML = (mcp.tools || []).slice(0, 18).map((t) => `
        <span class="px-2 py-0.5 rounded bg-dark-surface-container-lowest border border-dark-outline-variant text-dark-primary">${escapeHtml(t.name)}</span>
      `).join("");
    }
    _cachedMcpConfig = JSON.stringify(mcp.stdio_config || {}, null, 2);
    if ($("#mcpConfigPre")) $("#mcpConfigPre").textContent = _cachedMcpConfig;

    const latest = ev.latest;
    if ($("#evalPassRateBadge")) {
      const rate = latest ? latest.pass_rate : ((ev.history || [])[0]?.pass_rate ?? "--");
      $("#evalPassRateBadge").textContent = `${rate}%`;
    }
    if ($("#evalHistoryBox")) {
      const rows = ev.history || [];
      $("#evalHistoryBox").innerHTML = rows.length
        ? rows.map((r) => `<div class="flex justify-between p-1.5 rounded bg-dark-surface-container-lowest border border-dark-outline-variant"><span>${escapeHtml(r.model)} · ${r.passed}/${r.total}</span><strong class="text-success">${r.pass_rate}%</strong></div>`).join("")
        : `<div class="text-dark-on-surface-variant">Click Run Fast Eval or Run Live LLM Eval above to record a benchmark.</div>`;
    }
    if ($("#evalChecksBox") && latest) {
      $("#evalChecksBox").innerHTML = (latest.checks || []).slice(0, 12).map((c) => `
        <div class="flex justify-between"><span>${escapeHtml(c.name)}</span><span class="${c.passed ? "text-success" : "text-dark-error"}">${c.passed ? "PASS" : "FAIL"} (${c.latency_ms}ms)</span></div>
      `).join("");
    }
  } catch (err) {
    toast(err.message, "error");
  }
}

function bindPillarsEvents() {
  $("#mbRecalcBtn")?.addEventListener("click", loadMoneyBasics);
  $("#runSecReviewBtn")?.addEventListener("click", async () => {
    await loadPillarsView();
    refreshMk6Kpis();
    toast("LLM Security Review refreshed", "success");
  });

  $("#secPromptScanForm")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const text = ($("#secPromptInput")?.value || "").trim();
    if (!text) return;
    const res = await api("/api/security/scan-prompt", { method: "POST", body: JSON.stringify({ text }) });
    if ($("#secPromptResult")) {
      $("#secPromptResult").textContent = res.flagged
        ? `BLOCKED (${res.patterns.join(", ")}) · Redacted secrets: ${res.secrets_redacted}`
        : `CLEAN · Redacted secrets: ${res.secrets_redacted}`;
    }
  });

  $("#copyMcpConfigBtn")?.addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(_cachedMcpConfig);
      toast("Copied MCP JSON config!", "success");
    } catch (_) {
      toast("Select config snippet to copy", "info");
    }
  });

  const runEval = async (live) => {
    toast(live ? "Running Live Ollama LLM Evaluation..." : "Running Fast Evaluation Suite...", "info");
    const rep = await api("/api/eval/run", { method: "POST", body: JSON.stringify({ include_live_llm: live }) });
    toast(`Evaluation: ${rep.passed}/${rep.total} passed (${rep.pass_rate}%)`, rep.failed === 0 ? "success" : "error");
    await Promise.all([loadPillarsView(), refreshMk6Kpis()]);
  };
  $("#evalRunFastBtn")?.addEventListener("click", () => runEval(false));
  $("#evalRunLiveBtn")?.addEventListener("click", () => runEval(true));

  $("#safetyUrlForm")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const url = ($("#safetyUrlInput")?.value || "").trim();
    if (!url) return;
    const res = await api("/api/safety/check-url", { method: "POST", body: JSON.stringify({ url }) });
    if ($("#safetyUrlResult")) {
      $("#safetyUrlResult").textContent = `[${String(res.verdict).toUpperCase()} · ${res.risk_score}/100] ${(res.reasons || []).join("; ")}`;
    }
  });

  $("#safetyMsgForm")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const text = ($("#safetyMsgInput")?.value || "").trim();
    if (!text) return;
    const res = await api("/api/safety/check-message", { method: "POST", body: JSON.stringify({ text }) });
    if ($("#safetyMsgResult")) {
      $("#safetyMsgResult").textContent = `[${String(res.verdict).toUpperCase()} · ${res.risk_score}/100] ${(res.findings || []).join("; ")}`;
    }
  });

  $("#safetyPwForm")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const password = $("#safetyPwInput")?.value || "";
    if (!password) return;
    const res = await api("/api/safety/password-hygiene", { method: "POST", body: JSON.stringify({ password }) });
    if ($("#safetyPwResult")) {
      $("#safetyPwResult").textContent = `[${String(res.strength).toUpperCase()} · ${res.entropy_bits} bits] ${(res.warnings || []).join(" ")}`;
    }
  });
}

bindStorageBackupEvents();
bindPlaneEvents();
bindPillarsEvents();
init();
