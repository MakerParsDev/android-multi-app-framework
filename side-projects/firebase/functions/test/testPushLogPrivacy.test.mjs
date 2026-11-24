import assert from "node:assert/strict";
import { after, before, mock, test } from "node:test";
import { createRequire } from "node:module";
const require = createRequire(import.meta.url);
const { initializeApp, getApps, getApp, deleteApp } = require("firebase-admin/app");
const { getAuth } = require("firebase-admin/auth");
const { getFirestore } = require("firebase-admin/firestore");
const { getMessaging } = require("firebase-admin/messaging");
const logger = require("firebase-functions/logger");
const { sendTestNotification } = require("../lib/sendTestNotification.js");

const token = "synthetic-private-token-" + "x".repeat(80);
const uid = "synthetic-private-admin";
const email = "synthetic-private@example.invalid";
const installationId = "synthetic-private-installation";
let ownsApp = false;
let logs, sends, scenario;

before(() => {
  if (getApps().length === 0) {
    initializeApp({ projectId: "demo-test-push-log-tests" });
    ownsApp = true;
  }
  logs = [];
  sends = [];
  mock.method(logger, "info", (...args) => logs.push(args));
  mock.method(logger, "error", (...args) => logs.push(args));
  mock.method(getAuth(), "verifyIdToken", async (_token, checkRevoked) => {
    assert.equal(checkRevoked, true);
    return { uid, email };
  });
  mock.method(getFirestore(), "collection", (name) => ({
    doc(id) {
      if (name === "admins") {
        assert.equal(id, uid);
        return { get: async () => ({ exists: true, data: () => ({ enabled: true, role: "admin" }) }) };
      }
      assert.equal(name, "devices");
      assert.equal(id, installationId);
      return { get: async () => {
        if (scenario === "lookup-error") throw new Error(token + " " + installationId);
        if (scenario === "missing") return { exists: false };
        return { exists: true, data: () => ({ fcmToken: scenario === "invalid-token" ? "bad" : token }) };
      } };
    },
  }));
  mock.method(getMessaging(), "send", async (message) => {
    sends.push(message);
    if (scenario === "send-error") throw new Error(token + " " + email);
    return "synthetic-message-id";
  });
});

after(async () => {
  mock.restoreAll();
  if (ownsApp) await deleteApp(getApp());
});

async function invoke(body) {
  const headers = { "content-type": "application/json", authorization: "Bearer synthetic-auth" };
  const req = { method: "POST", body, headers,
    get(key) { return headers[key.toLowerCase()]; } };
  const res = { status(code) { this.code = code; return this; },
    json(payload) { this.payload = payload; return this; },
    setHeader() {}, getHeader() { return undefined; }, header() { return this; },
    end() {}, on() {}, writeHead() {} };
  await sendTestNotification(req, res);
  return res;
}

test("test notification logs only bounded operational metadata", async () => {
  scenario = "success";
  const before = logs.length;
  const res = await invoke({ installationId, data: { "synthetic-private-key": "synthetic-private-value" } });
  assert.equal(res.code, 200);
  assert.equal(res.payload.messageId, "synthetic-message-id");
  assert.equal(res.payload.installationId, installationId);
  assert.equal(sends.at(-1).token, token);
  assert.deepEqual(logs.slice(before), [["Admin test push sent", {
    useNotificationPayload: false, targetType: "installationId",
  }]]);
});

for (const [name, code, message] of [
  ["missing", 404, "Device not found. Check the installation ID and try again."],
  ["invalid-token", 400, "Device has no valid notification token. Open the app to refresh registration."],
  ["lookup-error", 500, "Failed to send test push"],
  ["send-error", 500, "Failed to send test push"],
]) {
  test("test push fails without leaking identity or SDK errors: " + name, async () => {
    scenario = name;
    const before = logs.length;
    const beforeSends = sends.length;
    const res = await invoke({ installationId });
    assert.equal(res.code, code);
    assert.deepEqual(res.payload, { error: message });
    assert.equal(sends.length, beforeSends + (name === "send-error" ? 1 : 0));
    assert.deepEqual(logs.slice(before), [["Admin test push failed", { statusCode: code }]]);
  });
}
