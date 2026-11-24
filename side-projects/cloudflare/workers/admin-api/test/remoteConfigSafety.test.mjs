import assert from "node:assert/strict";
import { generateKeyPairSync, sign } from "node:crypto";
import { test, mock } from "node:test";
import { inspect } from "node:util";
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

const team = "synthetic-access.example.invalid";
const aud = "synthetic-rc-aud";
const signingKey = generateKeyPairSync("rsa", { modulusLength: 2048 });
const encode = (data) => Buffer.from(JSON.stringify(data)).toString("base64url");
const unsigned = encode({ alg: "RS256", kid: "test-key" }) + "." +
  encode({ iss: "https://" + team, aud: [aud], email, exp: Math.floor(Date.now() / 1000) + 3600 });
const jwt = unsigned + "." + sign("RSA-SHA256", Buffer.from(unsigned), signingKey.privateKey).toString("base64url");
const env = {
  ADMIN_ACCESS_TEAM_DOMAIN: team, ADMIN_ACCESS_AUD: aud, FIREBASE_PROJECT_ID: project,
  FIREBASE_SERVICE_ACCOUNT_JSON: JSON.stringify({
    client_email: "fixture@example.invalid",
    private_key: signingKey.privateKey.export({ type: "pkcs8", format: "pem" }),
    token_uri: "https://oauth2.googleapis.com/token",
  }),
};
for (const scenario of [...cases, "auth-get", "auth-update"]) {
  test("Remote Config guards and safe diagnostics: " + scenario, async () => {
    const { default: worker } = await import("../.test-dist/index.js?remoteConfig=" + scenario);
    const logs = [], calls = [];
    for (const level of ["warn", "error", "info", "log"]) mock.method(console, level, (...args) => logs.push(inspect(args, { depth: 8 })));
    mock.method(globalThis, "fetch", async (url, options) => {
      const address = String(url);
      if (address === "https://" + team + "/cdn-cgi/access/certs") {
        if (scenario.startsWith("auth-")) throw new Error(detail + " " + jwt);
        return json({ keys: [{ ...signingKey.publicKey.export({ format: "jwk" }), kid: "test-key" }] });
      }
      if (address === "https://oauth2.googleapis.com/token") return json({ access_token: token, expires_in: 3600 });
      if (address === rcUrl) return providerResponse(scenario, options, calls);
      throw new Error("Unexpected provider in synthetic test");
    });
    try {
      const get = isGet(scenario) || scenario === "auth-get";
      const response = await worker.fetch(new Request("https://worker.example.invalid/" + (get ? "adminGetRemoteConfig" : "adminUpdateRemoteConfig"), {
        method: get ? "GET" : "POST",
        headers: { "content-type": "application/json", "Cf-Access-Jwt-Assertion": jwt },
        ...(get ? {} : { body: JSON.stringify(editBody(scenario)) }),
      }), env);
      const body = await response.json();
      if (scenario.startsWith("auth-")) {
        assert.equal(response.status, 401);
        assert.deepEqual(body, { error: "Invalid Cloudflare Access token" });
        assert.deepEqual(calls, []);
      } else {
        checkResult(scenario, response.status, body, calls);
      }
      if (response.status !== 200) {
        if (!scenario.endsWith("client-version") || scenario === "stale-client-version") {
          assert.ok(logs.length > 0, "failure must remain observable");
        }
        for (const marker of [detail, token, jwt, value, email]) assert.ok(!JSON.stringify(body).includes(marker));
      }
      checkLogs(logs);
      assert.ok(!logs.join("\n").includes(jwt));
    } finally {
      mock.restoreAll();
    }
  });
}
