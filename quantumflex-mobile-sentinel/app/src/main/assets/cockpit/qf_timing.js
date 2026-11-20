// Request timing for signed requests. Pure functions; unit-tested with node --test.
//
// A signed request has two unrelated phases: StrongBox signing on the phone, then the
// network round trip. A single timeout created before signing made slow signing eat the
// network budget. Now the network timeout starts only after signing, and an optional
// overall deadline bounds the whole operation.

// Milliseconds to allow the network phase, or null when no timeout is configured.
// Throws a TimeoutError if the overall deadline is already spent.
function qfNetworkTimeout(startedAt, now, networkTimeoutMs, deadlineMs) {
  let budget = (typeof networkTimeoutMs === 'number') ? networkTimeoutMs : null;
  if (typeof deadlineMs === 'number') {
    const remaining = deadlineMs - (now - startedAt);
    if (remaining <= 0) throw new DOMException('overall deadline exceeded before network phase', 'TimeoutError');
    budget = (budget === null) ? remaining : Math.min(budget, remaining);
  }
  return budget;
}

// Resolves with the promise's value, or rejects with TimeoutError after ms.
function qfWithDeadline(promise, ms) {
  if (typeof ms !== 'number') return promise;
  let timer;
  const deadline = new Promise((_, reject) => {
    timer = setTimeout(() => reject(new DOMException('overall deadline exceeded during signing', 'TimeoutError')), ms);
  });
  return Promise.race([promise, deadline]).finally(() => clearTimeout(timer));
}

if (typeof module !== 'undefined') module.exports = { qfNetworkTimeout, qfWithDeadline };
