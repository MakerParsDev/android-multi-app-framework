import assert from "node:assert/strict";
import { generateKeyPairSync, sign } from "node:crypto";
import { test, mock } from "node:test";
import { inspect } from "node:util";

const team = "synthetic-access.example.invalid";
const aud = "synthetic-test-push-audience";
const project = "demo-test-push-privacy";
const email = "synthetic-admin@example.invalid";
const installationId = "synthetic-private-installation";
const token = "synthetic-private-device-token-" + "x".repeat(80);
const detail = "synthetic-private-provider-error";
const accessToken = "synthetic-private-oauth-token";
const key = generateKeyPairSync("rsa", { modulusLength: 2048 });
const encode = (value) => Buffer.from(JSON.stringify(value)).toString("base64url");
const json = (value, status = 200) => new Response(JSON.stringify(value), { status });
const unsigned = encode({ alg: "RS256", kid: "test-key" }) + "." +
  encode({ iss: "https://" + team, aud: [aud], email, exp: Math.floor(Date.now() / 1000) + 3600 });
const jwt = unsigned + "." + sign("RSA-SHA256", Buffer.from(unsigned), key.privateKey).toString("base64url");
const env = {
  ADMIN_ACCESS_TEAM_DOMAIN: team,
  ADMIN_ACCESS_AUD: aud,
  FIREBASE_PROJECT_ID: project,
  FIREBASE_SERVICE_ACCOUNT_JSON: JSON.stringify({
    client_email: "synthetic-service@example.invalid",
    private_key: key.privateKey.export({ type: "pkcs8", format: "pem" }),
    token_uri: "https://oauth2.googleapis.com/token",
  }),
};

for (const scenario of ["access", "oauth", "firestore", "missing", "invalid-token", "fcm", "transport", "success"]) {
  test("test notification preserves safe diagnostics: " + scenario, async () => {
    const { default: worker } = await import("../.test-dist/index.js?testPush=" + scenario);
    const logs = [];
    const calls = [];
    for (const level of ["warn", "error", "info", "log"]) {
      mock.method(console, level, (...args) => logs.push(inspect(args, { depth: 8 })));
    }
    mock.method(globalThis, "fetch", async (url, options) => {
      const address = String(url);
      if (address === "https://" + team + "/cdn-cgi/access/certs") {
        calls.push("access");
        if (scenario === "access") throw new Error(detail + " " + jwt);
        return json({ keys: [{ ...key.publicKey.export({ format: "jwk" }), kid: "test-key" }] });
      }
      if (address === "https://oauth2.googleapis.com/token") {
        calls.push("oauth");
        return scenario === "oauth" ? json({ error: detail }, 403) : json({ access_token: accessToken, expires_in: 3600 });
      }
      if (address === "https://firestore.googleapis.com/v1/projects/" + project + "/databases/(default)/documents/devices/" + installationId) {
        calls.push("firestore");
        assert.equal(options.method, "GET");
        if (scenario === "firestore") return json({ error: detail + " " + installationId }, 403);
        if (scenario === "missing") return json({}, 404);
        return json({ fields: {
          fcmToken: { stringValue: scenario === "invalid-token" ? "bad" : token },
          packageName: { stringValue: "com.example.synthetic" },
          locale: { stringValue: "tr-TR" },
        } });
      }
      if (address === "https://fcm.googleapis.com/v1/projects/" + project + "/messages:send") {
        calls.push("fcm");
        assert.equal(options.method, "POST");
        assert.equal(JSON.parse(options.body).message.token, token);
        assert.equal(JSON.parse(options.body).message.data.title, "Synthetic");
        if (scenario === "transport") throw new Error(detail + " " + token + " " + accessToken);
        if (scenario === "fcm") return json({ error: { message: detail + " " + token + " " + email } }, 400);
        return json({ name: "projects/demo/messages/synthetic-success" });
      }
      throw new Error("Unexpected provider in synthetic test");
    });
    try {
      const response = await worker.fetch(new Request("https://worker.example.invalid/sendTestNotification", {
        method: "POST",
        headers: { "content-type": "application/json", "Cf-Access-Jwt-Assertion": jwt },
        body: JSON.stringify({ installationId, title: "Synthetic", body: "Synthetic body" }),
      }), env);
      const body = await response.json();
      if (scenario === "success") {
        assert.equal(response.status, 200);
        assert.deepEqual(body, { success: true, messageId: "projects/demo/messages/synthetic-success",
          mode: "data-only", targetType: "installationId", installationId,
          packageName: "com.example.synthetic", locale: "tr-TR" });
        assert.deepEqual(calls, ["access", "oauth", "firestore", "fcm"]);
        return;
      }
      assert.equal(response.status, scenario === "access" ? 401 : ["oauth", "firestore"].includes(scenario) ? 502 : 500);
      const expected = scenario === "access" ? "Invalid Cloudflare Access token"
        : ["oauth", "firestore"].includes(scenario) ? "Firestore data unavailable. Try again later."
        : scenario === "missing" ? "Device unavailable. Check the installation ID and try again."
        : scenario === "invalid-token" ? "Device has no valid notification token. Open the app to refresh registration."
        : "Failed to send test push. Check device registration and try again.";
      assert.deepEqual(body, { error: expected });
      assert.equal(calls.includes("fcm"), ["fcm", "transport"].includes(scenario));
      assert.ok(logs.length > 0, "failure must remain observable");
      for (const marker of [token, installationId, detail, accessToken, email, jwt]) {
        assert.ok(!logs.join("\n").includes(marker), "private fixture marker reached logs");
        assert.ok(!JSON.stringify(body).includes(marker), "private fixture marker reached error response");
      }
    } finally {
      mock.restoreAll();
    }
  });
}
