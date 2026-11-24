import test, { mock } from "node:test";
import assert from "node:assert/strict";
import { inspect } from "node:util";
import worker from "../.test-dist/index.js";

const secret = "synthetic-private-captcha-secret";
const token = "synthetic-private-captcha-token";
const detail = "synthetic-private-provider-error";
const ip = "192.0.2.43";

for (const scenario of ["transport", "malformed", "http-error", "success"]) {
  test("recaptcha provider failure boundary: " + scenario, async () => {
    const logs = [], calls = [];
    mock.method(console, "error", (...args) => logs.push(args));
    mock.method(globalThis, "fetch", async (url, options) => {
      calls.push({ url, options });
      if (scenario === "transport") throw new Error([secret, token, detail, ip].join(" "));
      if (scenario === "malformed") return new Response(detail, { status: 200 });
      if (scenario === "http-error") return new Response(detail, { status: 503 });
      return Response.json({ success: true, hostname: "parsfilo.com", action: "login", score: 0.9 });
    });
    try {
      const response = await worker.fetch(new Request("https://content.test/api/recaptcha-verify", {
        method: "POST",
        headers: { "content-type": "application/json", origin: "https://parsfilo.com", "CF-Connecting-IP": ip },
        body: JSON.stringify({ token, action: "login" }),
      }), { GOOGLE_RECAPTCHA_SECRET_KEY: secret });
      assert.equal(calls.length, 1);
      assert.equal(calls[0].url, "https://www.google.com/recaptcha/api/siteverify");
      assert.equal(calls[0].options.body.get("secret"), secret);
      assert.equal(calls[0].options.body.get("response"), token);
      assert.equal(calls[0].options.body.get("remoteip"), ip);
      if (scenario === "success") {
        assert.equal(response.status, 200);
        assert.deepEqual(await response.json(), { success: true, score: 0.9, action: "login", hostname: "parsfilo.com", errorCodes: [] });
        assert.deepEqual(logs, []);
      } else if (scenario === "http-error") {
        assert.equal(response.status, 502);
        assert.deepEqual(await response.json(), { success: false, error: "reCAPTCHA provider error" });
      } else {
        assert.equal(response.status, 500);
        assert.deepEqual(await response.json(), { error: "Failed to verify recaptcha token" });
        assert.deepEqual(logs, [["[content-api] recaptcha verification failed"]]);
      }
      const output = inspect(logs, { depth: 8 });
      for (const marker of [secret, token, detail, ip]) {
        assert.ok(!output.includes(marker), "private marker in diagnostics");
      }
    } finally {
      mock.restoreAll();
    }
  });
}
