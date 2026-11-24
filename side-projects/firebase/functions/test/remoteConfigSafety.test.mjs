import assert from "node:assert/strict";
import { after, before, mock, test } from "node:test";
import { inspect } from "node:util";
import { createRequire } from "node:module";
const require = createRequire(import.meta.url);
const { initializeApp, getApps, getApp, deleteApp } = require("firebase-admin/app");
const { getAuth } = require("firebase-admin/auth");
const { getFirestore } = require("firebase-admin/firestore");
const { GoogleAuth } = require("google-auth-library");
const logger = require("firebase-functions/logger");
const project = "demo-rc-privacy";
const uid = "synthetic_private_uid";
const email = "synthetic-admin@example.invalid";
const keyName = "synthetic_private_key";
const groupName = "synthetic-private-group";
const value = "synthetic-private-value";
const token = "synthetic-private-oauth-token";
const detail = "synthetic-private-provider-detail";
const etag = '"synthetic-etag"';
const rcUrl = "https://firebaseremoteconfig.googleapis.com/v1/projects/" + project + "/remoteConfig";
const template = {
  parameters: { keep: { defaultValue: { value: "keep" } } },
  parameterGroups: { [groupName]: { description: "group", parameters: {
    [keyName]: { defaultValue: { value: "old" }, description: "keep description", conditionalValues: { sample: { value: "conditional" } } },
  } } },
  conditions: [{ name: "sample", expression: "true" }],
  version: { versionNumber: "3" },
};
const json = (body, status = 200, headers = {}) => new Response(JSON.stringify(body), { status, headers });
const requestBody = { key: keyName, groupName, value, expectedEtag: etag };
function editBody(scenario) {
  if (scenario === "missing-client-version") {
    const { expectedEtag, ...body } = requestBody;
    return body;
  }
  if (scenario === "blank-client-version") return { ...requestBody, expectedEtag: " " };
  if (scenario === "wildcard-client-version") return { ...requestBody, expectedEtag: "*" };
  if (scenario === "stale-client-version") return { ...requestBody, expectedEtag: '"older-version"' };
  return requestBody;
}
function providerResponse(scenario, options, calls) {
  const method = options.method;
  calls.push(method);
  const headers = new Headers(options.headers);
  assert.equal(headers.get("authorization"), "Bearer " + token);
  if (method === "GET") {
    assert.equal(headers.get("accept-encoding"), "gzip");
    if (scenario === "transport-get") throw new Error(detail + " " + token);
    if (scenario === "get-error" || scenario === "prefetch-error") return json({ error: detail + " " + token }, 403);
    const tag = scenario === "missing" ? {} : { etag: scenario === "blank" ? " " : scenario === "wildcard" ? "*" : etag };
    return json(template, 200, tag);
  }
  assert.equal(method, "PUT");
  if (["missing", "blank", "wildcard"].includes(scenario)) {
    // Deliberately allow the unsafe write to be observed by the assertions.
    return json({});
  }
  assert.equal(headers.get("if-match"), etag);
  assert.deepEqual(JSON.parse(options.body), {
    parameters: template.parameters,
    parameterGroups: { [groupName]: { ...template.parameterGroups[groupName], parameters: {
      [keyName]: { ...template.parameterGroups[groupName].parameters[keyName], defaultValue: { value } },
    } } },
    conditions: template.conditions,
  });
  if (scenario === "transport-put") throw new Error(detail + " " + token);
  if (scenario === "conflict") return json({ error: detail + " " + value }, 409);
  if (scenario === "precondition") return json({ error: detail + " " + value }, 412);
  return json({});
}
const cases = ["get-error", "prefetch-error", "conflict", "precondition", "missing", "blank", "wildcard",
  "missing-client-version", "blank-client-version", "wildcard-client-version", "stale-client-version",
  "transport-get", "transport-put", "get-success", "update-success"];
const isGet = (scenario) => ["get-error", "transport-get", "get-success"].includes(scenario);
function checkResult(scenario, status, body, calls) {
  if (scenario === "get-success") {
    assert.equal(status, 200);
    assert.deepEqual(body, { ...template, etag });
    assert.deepEqual(calls, ["GET"]);
  } else if (scenario === "update-success") {
    assert.equal(status, 200);
    assert.deepEqual(body, { success: true, key: keyName, groupName });
    assert.deepEqual(calls, ["GET", "PUT"]);
  } else if (["missing", "blank", "wildcard"].includes(scenario)) {
    assert.equal(status, 502);
    assert.deepEqual(body, { error: "Remote Config version unavailable. Refresh and try again." });
    assert.deepEqual(calls, ["GET"], "no update without a concrete ETag");
  } else if (["missing-client-version", "blank-client-version", "wildcard-client-version"].includes(scenario)) {
    assert.equal(status, 400);
    assert.deepEqual(body, { error: "Remote Config version required. Refresh before saving." });
    assert.deepEqual(calls, [], "no provider calls for unversioned edits");
  } else if (scenario === "stale-client-version") {
    assert.equal(status, 409);
    assert.deepEqual(body, { error: "Remote Config changed. Refresh before saving again." });
    assert.deepEqual(calls, ["GET"], "no update after an intervening edit");
  } else if (["conflict", "precondition"].includes(scenario)) {
    assert.equal(status, 409);
    assert.deepEqual(body, { error: "Remote Config changed. Refresh before saving again." });
    assert.deepEqual(calls, ["GET", "PUT"], "no forced retry");
  } else if (scenario.startsWith("transport")) {
    assert.equal(status, 500);
    assert.deepEqual(calls, scenario === "transport-get" ? ["GET"] : ["GET", "PUT"]);
  } else {
    assert.equal(status, 502);
    assert.deepEqual(body, { error: "Remote Config API: HTTP 403" });
    assert.deepEqual(calls, ["GET"]);
  }
}
function checkLogs(logs) {
  for (const marker of [uid, email, keyName, groupName, value, token, detail, etag]) {
    assert.ok(!logs.join("\n").includes(marker), "private fixture marker reached logs");
  }
}

const { adminGetRemoteConfig, adminUpdateRemoteConfig } = require("../lib/adminRemoteConfig.js");
let ownsApp = false;
let logs, calls, scenario;
before(() => {
  if (getApps().length === 0) {
    initializeApp({ projectId: project });
    ownsApp = true;
  }
  logs = [];
  calls = [];
  for (const level of ["warn", "error", "info"]) mock.method(logger, level, (...args) => logs.push(inspect(args, { depth: 8 })));
  mock.method(getAuth(), "verifyIdToken", async (_token, checkRevoked) => {
    assert.equal(checkRevoked, true);
    return { uid, email };
  });
  mock.method(getFirestore(), "collection", (name) => {
    assert.equal(name, "admins");
    return { doc(id) {
      assert.equal(id, uid);
      return { get: async () => ({ exists: true, data: () => ({ enabled: true, role: "admin" }) }) };
    } };
  });
  mock.method(GoogleAuth.prototype, "getClient", async () => ({ getAccessToken: async () => ({ token }) }));
  mock.method(globalThis, "fetch", async (url, options) => {
    assert.equal(String(url), rcUrl);
    return providerResponse(scenario, options, calls);
  });
});
after(async () => {
  mock.restoreAll();
  if (ownsApp) await deleteApp(getApp());
});
for (const item of cases) {
  test("Remote Config guards and safe diagnostics: " + item, async () => {
    scenario = item;
    const headers = { "content-type": "application/json", authorization: "Bearer synthetic-auth" };
    const req = { method: isGet(scenario) ? "GET" : "POST", headers, body: editBody(scenario),
      get(key) { return headers[key.toLowerCase()]; } };
    const res = { status(code) { this.code = code; return this; },
      json(payload) { this.payload = payload; return this; },
      setHeader() {}, getHeader() { return undefined; }, header() { return this; }, end() {}, on() {}, writeHead() {} };
    const beforeLogs = logs.length, beforeCalls = calls.length;
    await (isGet(scenario) ? adminGetRemoteConfig : adminUpdateRemoteConfig)(req, res);
    checkResult(scenario, res.code, res.payload, calls.slice(beforeCalls));
    if (!scenario.endsWith("client-version") || scenario === "stale-client-version") {
      assert.ok(logs.length > beforeLogs, "operation remains observable");
    }
    checkLogs(logs.slice(beforeLogs));
    if (res.code !== 200) {
      for (const marker of [detail, token, value, email]) assert.ok(!JSON.stringify(res.payload).includes(marker));
    }
  });
}
