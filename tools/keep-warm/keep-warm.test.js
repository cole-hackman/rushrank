import test from 'node:test';
import assert from 'node:assert/strict';
import { HEALTH_URL, keepWarm } from './keep-warm.js';

function fakeFetch(...outcomes) {
  const calls = [];
  const fn = async (url, init) => {
    calls.push({ url, init });
    const outcome = outcomes.shift();
    if (outcome instanceof Error) throw outcome;
    return new Response('{}', { status: outcome });
  };
  return { fn, calls };
}

test('one ping is enough when the backend answers', async () => {
  const { fn, calls } = fakeFetch(200);
  await keepWarm(fn);
  assert.equal(calls.length, 1);
  assert.equal(calls[0].url, HEALTH_URL);
  assert.ok(calls[0].init.signal instanceof AbortSignal);
});

test('retries once after an error status', async () => {
  const { fn, calls } = fakeFetch(502, 200);
  await keepWarm(fn);
  assert.equal(calls.length, 2);
});

test('retries once after a network error', async () => {
  const { fn, calls } = fakeFetch(new Error('connection reset'), 200);
  await keepWarm(fn);
  assert.equal(calls.length, 2);
});

test('fails the run when the backend stays down', async () => {
  const { fn, calls } = fakeFetch(500, new DOMException('late', 'TimeoutError'));
  await assert.rejects(keepWarm(fn), /did not answer 200: timeout/);
  assert.equal(calls.length, 2);
});
