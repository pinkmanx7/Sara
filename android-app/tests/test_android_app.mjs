import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { createRequire } from "node:module";

const require = createRequire(import.meta.url);
const { validateSecureEndpoint } = require("../www/app.js");

const root = path.resolve(import.meta.dirname, "..");

test("validateSecureEndpoint allows HTTPS and private LAN HTTP only", () => {
  assert.equal(validateSecureEndpoint("https://sara.example.com:8443").ok, true);
  assert.equal(validateSecureEndpoint("http://192.168.1.25:8000").ok, true);
  assert.equal(validateSecureEndpoint("http://10.136.133.69:8000").ok, true);
  assert.equal(validateSecureEndpoint("http://127.0.0.1:8000").ok, true);

  // Block public unencrypted HTTP & dangerous schemes
  assert.equal(validateSecureEndpoint("http://evil-domain.com:8000").ok, false);
  assert.equal(validateSecureEndpoint("javascript:alert(1)").ok, false);
  assert.equal(validateSecureEndpoint("file:///etc/passwd").ok, false);
});

test("AndroidManifest enforces allowBackup=false and networkSecurityConfig", () => {
  const manifest = fs.readFileSync(
    path.join(root, "android", "app", "src", "main", "AndroidManifest.xml"),
    "utf8"
  );
  assert.match(manifest, /android:allowBackup="false"/);
  assert.match(manifest, /android:usesCleartextTraffic="false"/);
  assert.match(manifest, /android:networkSecurityConfig="@xml\/network_security_config"/);
});

test("network_security_config blocks cleartext globally and restricts to LAN", () => {
  const nsc = fs.readFileSync(
    path.join(root, "android", "app", "src", "main", "res", "xml", "network_security_config.xml"),
    "utf8"
  );
  assert.match(nsc, /<base-config cleartextTrafficPermitted="false">/);
  assert.match(nsc, /<domain-config cleartextTrafficPermitted="true">/);
});
