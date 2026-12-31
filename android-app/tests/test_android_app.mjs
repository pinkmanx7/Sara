import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { createRequire } from "node:module";

const require = createRequire(import.meta.url);
const { validateSecureEndpoint } = require("../www/app.js");

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const root = path.resolve(__dirname, "..");

test("validateSecureEndpoint allows HTTPS and private Wi-Fi/Hotspot HTTP only", () => {
  assert.equal(validateSecureEndpoint("https://sara.example.com:8443").ok, true);
  assert.equal(validateSecureEndpoint("http://192.168.43.12:8000").ok, true);
  assert.equal(validateSecureEndpoint("http://172.20.10.5:8000").ok, true);
  assert.equal(validateSecureEndpoint("http://10.136.133.69:8000").ok, true);
  assert.equal(validateSecureEndpoint("http://127.0.0.1:8000").ok, true);

  // Block public unencrypted HTTP & dangerous schemes
  assert.equal(validateSecureEndpoint("http://evil-domain.com:8000").ok, false);
  assert.equal(validateSecureEndpoint("javascript:alert(1)").ok, false);
  assert.equal(validateSecureEndpoint("file:///etc/passwd").ok, false);
});

test("www/index.html uses relative ./app.js and ./manifest.webmanifest for APK compatibility", () => {
  const html = fs.readFileSync(path.join(root, "www", "index.html"), "utf8");
  assert.match(html, /src="\.\/app\.js"/);
  assert.match(html, /href="\.\/manifest\.webmanifest"/);
  assert.match(html, /id="splash"[\s\S]*SARA AGENT/);
  assert.match(html, /id="proTickerBar"/);
  assert.match(html, /id="mobileAgentGrid"/);
  assert.match(html, /id="mobileApprovalsList"/);
  assert.match(html, /id="mobileRunPipelineBtn"/);
  assert.match(html, /id="mobilePlaneList"/);
  assert.match(html, /id="mobilePlaneAddBtn"/);
  assert.match(html, /id="mobileGpuSummary"/);
  assert.match(html, /id="mobileFinLogBtn"/);
  assert.match(html, /id="mobileBackupNowBtn"/);
  assert.match(html, /id="mobilePruneBtn"/);
  assert.match(html, /id="mobileEncBackupBtn"/);
  assert.match(html, /id="mobilePhoneDigestBox"/);
  assert.match(html, /id="mobileDocSearchBtn"/);
  assert.match(html, /id="mobileEcoMemBtn"/);
  assert.match(html, /id="mobileDeepSweepBtn"/);
  assert.match(html, /id="mobileSafetyCard"/);
  assert.match(html, /id="mobileMoneyBasicsBar"/);
  assert.match(html, /id="proTickerTok"/);
  assert.match(html, /id="mobileVoiceModelSelect"/);
  assert.match(html, /id="mobileVoiceSwitchBtn"/);
});

test("AndroidManifest enforces allowBackup=false and networkSecurityConfig", () => {
  const manifest = fs.readFileSync(
    path.join(root, "android", "app", "src", "main", "AndroidManifest.xml"),
    "utf8"
  );
  assert.match(manifest, /android:allowBackup="false"/);
  assert.match(manifest, /android:networkSecurityConfig="@xml\/network_security_config"/);
});
