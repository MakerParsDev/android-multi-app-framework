import assert from 'node:assert/strict';
import { generateKeyPairSync, sign } from 'node:crypto';
import { test, mock } from 'node:test';
import { inspect } from 'node:util';
import { clearAppCheckJwksCache } from '../.test-dist/appCheck.js';

const projectNumber = '123456789';
const appId = '1:123456789:android:synthetic-app';
const uid = 'synthetic-private-uid';
const email = 'synthetic-private@example.invalid';
const purchaseToken = 'synthetic-private-purchase-token';
const providerDetail = 'synthetic-private-provider-detail';
const accessToken = 'synthetic-private-access-token';
const oauthUrl = 'https://oauth2.googleapis.com/token';
const key = generateKeyPairSync('rsa', { modulusLength: 2048 });
const encode = (value) => Buffer.from(JSON.stringify(value)).toString('base64url');
const json = (value, status = 200) => new Response(JSON.stringify(value), { status });
const now = Math.floor(Date.now() / 1000);
const unsigned = encode({ alg: 'RS256', typ: 'JWT', kid: 'synthetic-key' }) + '.' +
  encode({ iss: 'https://firebaseappcheck.googleapis.com/' + projectNumber,
    aud: ['projects/' + projectNumber], sub: appId, iat: now - 60, exp: now + 3600 });
const appCheck = unsigned + '.' + sign('RSA-SHA256', Buffer.from(unsigned), key.privateKey).toString('base64url');
const env = {
  FIREBASE_PROJECT_ID: 'demo-log-privacy',
  FIREBASE_PROJECT_NUMBER: projectNumber,
  FIREBASE_APP_CHECK_ALLOWED_APP_IDS: appId,
  FIREBASE_WEB_API_KEY: 'synthetic-key',
  VERIFY_PURCHASE_REQUIRE_APP_CHECK: 'true',
  FIREBASE_SERVICE_ACCOUNT_JSON: JSON.stringify({
    client_email: 'fixture@example.invalid',
    private_key: key.privateKey.export({ type: 'pkcs8', format: 'pem' }),
    token_uri: oauthUrl,
  }),
};

for (const scenario of ['inapp', 'subs', 'transport', 'oauth', 'firestore']) {
  test('purchase failure diagnostics exclude private values: ' + scenario, async () => {
    // Fresh module per case isolates the cached OAuth access token.
    const { default: worker } = await import('../.test-dist/index.js?case=' + scenario);
    clearAppCheckJwksCache();
    const calls = [];
    const logs = [];
    for (const level of ['error', 'warn', 'log', 'info']) {
      mock.method(console, level, (...args) => logs.push(inspect(args)));
    }
    const idToken = 'e30.' + encode({ sub: uid, auth_time: now - 60 }) + '.c2ln';
    mock.method(globalThis, 'fetch', async (url, options) => {
      const address = String(url);
      if (address.startsWith('https://identitytoolkit.googleapis.com/v1/accounts:lookup?')) {
        calls.push('lookup');
        assert.deepEqual(JSON.parse(options.body), { idToken });
        return json({ users: [{ localId: uid, email, validSince: String(now - 100) }] });
      }
      if (address === 'https://firebaseappcheck.googleapis.com/v1/jwks') {
        calls.push('appcheck');
        return json({ keys: [{ ...key.publicKey.export({ format: 'jwk' }), kid: 'synthetic-key', alg: 'RS256' }] });
      }
      if (address === oauthUrl) {
        calls.push('oauth');
        if (scenario === 'oauth') return json({ error: providerDetail }, 403);
        return json({ access_token: accessToken, expires_in: 3600 });
      }
      if (address.startsWith('https://androidpublisher.googleapis.com/androidpublisher/v3/applications/')) {
        calls.push('play');
        assert.ok(address.endsWith('/' + purchaseToken));
        if (scenario === 'transport') throw new Error(providerDetail + ' ' + purchaseToken);
        if (scenario === 'firestore') return json({ purchaseState: 0, acknowledgementState: 1 });
        return json({ error: { message: providerDetail + ' ' + purchaseToken } }, 403);
      }
      if (address.startsWith('https://firestore.googleapis.com/v1/projects/demo-log-privacy/')) {
        calls.push('firestore');
        assert.equal(options.method, 'PATCH');
        return json({ error: providerDetail + ' ' + uid + ' ' + email }, 403);
      }
      throw new Error('Unexpected provider in synthetic test');
    });
    try {
      const response = await worker.fetch(new Request('https://worker.example.invalid/verifyPurchase', {
        method: 'POST',
        headers: { 'content-type': 'application/json', authorization: 'Bearer ' + idToken, 'x-firebase-appcheck': appCheck },
        body: JSON.stringify({ packageName: 'com.example.synthetic', productId: 'premium',
          purchaseToken, purchaseType: scenario === 'subs' ? 'subs' : 'inapp' }),
      }), env);
      const body = await response.json();
      // Preserve the existing entitlement response semantics, including a
      // best-effort record write that can fail after Play verification succeeds.
      if (scenario === 'firestore') {
        assert.equal(response.status, 200);
        assert.equal(body.verified, true);
        assert.deepEqual(calls, ['lookup', 'appcheck', 'oauth', 'play', 'oauth', 'firestore']);
      } else {
        assert.equal(response.status, 502);
        assert.equal(body.verified, false);
        assert.deepEqual(calls, scenario === 'oauth' ? ['lookup', 'appcheck', 'oauth'] : ['lookup', 'appcheck', 'oauth', 'play']);
      }
      assert.ok(logs.length > 0, 'failure must remain observable');
      const diagnostics = logs.join('\n');
      for (const marker of [uid, email, purchaseToken, providerDetail, accessToken, idToken]) {
        assert.ok(!diagnostics.includes(marker), 'private fixture marker reached a diagnostic');
        assert.ok(!JSON.stringify(body).includes(marker), 'private fixture marker reached the response');
      }
    } finally {
      mock.restoreAll();
    }
  });
}
