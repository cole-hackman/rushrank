export const HEALTH_URL = 'https://rushrank-backend.onrender.com/health/db';

// Waking the backend can take about a minute.
const TIMEOUT_MS = 90_000;
const ATTEMPTS = 2;

async function ping(fetchFn) {
  try {
    const res = await fetchFn(HEALTH_URL, { signal: AbortSignal.timeout(TIMEOUT_MS) });
    await res.body?.cancel();
    return `HTTP ${res.status}`;
  } catch (err) {
    return err.name === 'TimeoutError' ? 'timeout' : String(err.message);
  }
}

export async function keepWarm(fetchFn = fetch) {
  let result;
  for (let attempt = 1; attempt <= ATTEMPTS; attempt++) {
    const start = Date.now();
    result = await ping(fetchFn);
    console.log(`attempt ${attempt}: ${result} in ${Date.now() - start} ms`);
    if (result === 'HTTP 200') return;
  }
  // Throwing marks the run as failed in the Cloudflare dashboard.
  throw new Error(`backend did not answer 200: ${result}`);
}
