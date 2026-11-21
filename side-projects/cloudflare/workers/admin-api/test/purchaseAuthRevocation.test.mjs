import assert from 'node:assert/strict';
import { afterEach, mock, test } from 'node:test';
import worker from '../.test-dist/index.js';

const UID = 'synthetic-owner';
const AUTH_TIME = 1700000000;
const LOOKUP = 'https://identitytoolkit.googleapis.com/v1/accounts:lookup?key=synthetic-key';
const PATHS = ['/verifyPurchase', '/verify-purchase', '/api/verify-purchase'];
const env = { FIREBASE_WEB_API_KEY: 'synthetic-key' };

function token(claims = { sub: UID, auth_time: AUTH_TIME }) {
  // Test-only opaque token: the stubbed Identity Platform endpoint is the
  // authentication authority. This is never sent to a real provider.
  return `e30.${Buffer.from(JSON.stringify(claims)).toString('base64url')}.c2ln`;
}

async function request(path, { account, claims, status = 200 }) {
  const idToken = token(claims);
  const lookup = mock.method(globalThis, 'fetch', async (url, options) => {
    assert.equal(url, LOOKUP, 'no Play or Firestore calls before the auth gate');
    assert.equal(options.method, 'POST');
    assert.deepEqual(JSON.parse(options.body), { idToken });
    return new Response(JSON.stringify({ users: account ? [account] : [] }), { status });
  });
  try {
    const response = await worker.fetch(new Request(`https://worker.example.invalid${path}`, {
      method: 'POST',
      headers: { 'authorization': `Bearer ${idToken}`, 'content-type': 'application/json' },
      body: '{}',
    }), env);
    assert.equal(lookup.mock.callCount(), 1);
    return { status: response.status, body: await response.json() };
  } finally {
    lookup.mock.restore();
  }
}

afterEach(() => mock.restoreAll());

for (const path of PATHS) {
  test(`${path} rejects disabled accounts before App Check or any write`, async () => {
    assert.deepEqual(await request(path, { account: { localId: UID, disabled: true } }),
      { status: 401, body: { error: 'Invalid Firebase Auth token' } });
  });
  test(`${path} rejects revoked sessions even when Identity Platform accepts lookup`, async () => {
    assert.deepEqual(await request(path, { account: { localId: UID, validSince: String(AUTH_TIME + 1) } }),
      { status: 401, body: { error: 'Invalid Firebase Auth token' } });
  });
}

for (const account of [
  { localId: UID, disabled: false, validSince: String(AUTH_TIME) },
  { localId: UID, validSince: String(AUTH_TIME - 1) },
  { localId: UID },
]) {
  test(`active account reaches existing App Check gate (${JSON.stringify(account)})`, async () => {
    assert.deepEqual(await request(PATHS[0], { account }),
      { status: 401, body: { error: 'Missing App Check token' } });
  });
}

for (const [label, account, claims] of [
  ['missing authentication time', { localId: UID }, { sub: UID }],
  ['invalid authentication time', { localId: UID }, { sub: UID, auth_time: '1700000000' }],
  ['wrong subject', { localId: UID }, { sub: 'different-user', auth_time: AUTH_TIME }],
  ['refreshed token from revoked session', { localId: UID, validSince: String(AUTH_TIME + 1) }, { sub: UID, auth_time: AUTH_TIME, iat: AUTH_TIME + 10 }],
  ['unsafe revocation timestamp', { localId: UID, validSince: '999999999999999999999' }, undefined],
  ['malformed revocation time', { localId: UID, validSince: 'garbage' }, undefined],
  ['malformed disabled state', { localId: UID, disabled: 'false' }, undefined],
  ['deleted account', null, undefined],
]) {
  test(`fails closed for ${label}`, async () => {
    assert.deepEqual(await request(PATHS[0], { account, claims }),
      { status: 401, body: { error: 'Invalid Firebase Auth token' } });
  });
}

test('Identity Platform rejection cannot be overridden by claims', async () => {
  assert.deepEqual(await request(PATHS[0], { account: { localId: UID }, status: 400 }),
    { status: 401, body: { error: 'Invalid Firebase Auth token' } });
});
