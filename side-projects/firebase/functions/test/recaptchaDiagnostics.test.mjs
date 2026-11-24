import assert from "node:assert/strict";
import { test, mock } from "node:test";
import { inspect } from "node:util";
import { createRequire } from "node:module";

const require = createRequire(import.meta.url);
const logger = require("firebase-functions/logger");
const { recaptchaVerify } = require("../lib/recaptchaVerify.js");
const token = "synthetic-private-captcha-token";
const secret = "synthetic-private-captcha-secret";
const action = "synthetic-private-action";
const host = "synthetic-private-host.example.invalid";
const detail = "synthetic-private-provider-error";
const ip = "192.0.2.42";
const valid = { success: true, hostname: "parsfilo.com", action, score: 0.9 };
const secretKeys = ["GOOGLE_RECAPTCHA_SECRET_KEY", "GOOGLE_reCAPTCHA_SECRET_KEY"];

async function invoke(overrides = {}) {
    const headers = { origin: "https://parsfilo.com", "content-type": "application/json", ...overrides.headers };
    const req = {
        method: overrides.method ?? "POST", ip, headers,
        body: overrides.body ?? { token, action },
        get: (name) => headers[name.toLowerCase()],
    };
    const res = {
        status(code) { this.code = code; return this; },
        json(payload) { this.payload = payload; return this; },
        setHeader() {}, getHeader() {}, header() {}, end() {}, on() {}, writeHead() {},
    };
    await recaptchaVerify(req, res);
    return res;
}

const cases = [
    { name: "provider rejection", answer: { ...valid, success: false, "error-codes": [detail] }, expected: [false, true, true, true] },
    { name: "hostname mismatch", answer: { ...valid, hostname: host }, expected: [true, false, true, true] },
    { name: "action mismatch", answer: { ...valid, action: detail }, expected: [true, true, false, true] },
    { name: "low score", answer: { ...valid, score: 0.49 }, expected: [true, true, true, false] },
    { name: "valid verification", answer: valid },
    { name: "optional action and score", answer: { success: true, hostname: "parsfilo.com" } },
    { name: "transport exception", transport: true, status: 500 },
    { name: "malformed provider JSON", malformed: true, status: 500 },
    { name: "HTTP provider failure", answer: { success: false, "error-codes": [detail] }, status: 502, upstreamStatus: 503 },
    { name: "unsupported method", input: { method: "GET" }, status: 405, noFetch: true },
    { name: "unsupported content type", input: { headers: { "content-type": "text/plain" } }, status: 415, noFetch: true },
    { name: "disallowed origin", input: { headers: { origin: "https://example.invalid" } }, status: 403, noFetch: true },
    { name: "invalid token", input: { body: { token: "bad", action } }, status: 400, noFetch: true },
    { name: "missing secret", missingSecret: true, status: 500, noFetch: true },
];

for (const scenario of cases) {
    test("reCAPTCHA validation and private diagnostics: " + scenario.name, async () => {
        const saved = Object.fromEntries(secretKeys.map((k) => [k, process.env[k]]));
        const logs = [], calls = [];
        for (const level of ["warn", "error", "info"]) {
            mock.method(logger, level, (...args) => logs.push({ level, args }));
        }
        try {
            for (const key of secretKeys) delete process.env[key];
            if (!scenario.missingSecret) process.env.GOOGLE_RECAPTCHA_SECRET_KEY = secret;
            mock.method(globalThis, "fetch", async (url, options) => {
                calls.push({ url, options });
                if (scenario.transport) throw new Error([detail, token, secret, ip].join(" "));
                if (scenario.malformed) return new Response(detail, { status: 200 });
                return Response.json(scenario.answer, { status: scenario.upstreamStatus ?? 200 });
            });
            const response = await invoke(scenario.input);
            assert.equal(response.code, scenario.status ?? 200);
            assert.equal(calls.length, scenario.noFetch ? 0 : 1);
            if (calls.length) {
                assert.equal(calls[0].url, "https://www.google.com/recaptcha/api/siteverify");
                assert.equal(calls[0].options.method, "POST");
                assert.equal(calls[0].options.body.get("secret"), secret);
                assert.equal(calls[0].options.body.get("response"), token);
                assert.equal(calls[0].options.body.get("remoteip"), ip);
            }
            if (response.code === 200) {
                assert.deepEqual(response.payload, {
                    success: !scenario.expected,
                    score: scenario.answer.score ?? 0,
                    action: scenario.answer.action ?? null,
                    hostname: scenario.answer.hostname ?? null,
                    errorCodes: scenario.answer["error-codes"] ?? [],
                });
            }
            if (scenario.expected) {
                const [providerAccepted, hostnameMatches, actionMatches, scoreMatches] = scenario.expected;
                assert.deepEqual(logs, [{ level: "warn", args: [
                    "recaptchaVerify validation failed",
                    { providerAccepted, hostnameMatches, actionMatches, scoreMatches },
                ] }]);
            } else if (scenario.transport || scenario.malformed) {
                assert.deepEqual(response.payload, { error: "Failed to verify recaptcha token" });
                assert.deepEqual(logs, [{ level: "error", args: ["recaptchaVerify failed"] }]);
            } else if (scenario.upstreamStatus) {
                assert.deepEqual(response.payload, { success: false, error: "reCAPTCHA provider error" });
            } else if (!scenario.missingSecret) {
                assert.deepEqual(logs, []);
            }
            const output = inspect(logs, { depth: 8 });
            for (const marker of [token, secret, action, host, detail, ip]) {
                assert.ok(!output.includes(marker), "private marker in diagnostics");
            }
        } finally {
            mock.restoreAll();
            for (const [key, value] of Object.entries(saved)) {
                if (value === undefined) delete process.env[key];
                else process.env[key] = value;
            }
        }
    });
}
