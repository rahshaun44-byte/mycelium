package com.quantumflex.sentinel

/**
 * Per-name fixed-window limiter for security events a hostile page can trigger at will.
 *
 * Guarantees (unit-tested):
 *  - Names are independent: flooding one event type never suppresses another.
 *  - Suppression is bounded: an event is only dropped within [windowMs] of its window's
 *    start, so a continuous flood still records [limit] events every window.
 *  - Suppression is never silent: the first overflow in a window yields [Verdict.Mark], and
 *    the exact number dropped is handed back ([Verdict.droppedInPreviousWindow]) with the
 *    next event of that name once the window has rolled over.
 *
 * Pure JVM; the clock is injected.
 */
class EventRateLimiter(
    private val limit: Int,
    private val windowMs: Long,
    private val clock: () -> Long
) {
    init { require(limit > 0 && windowMs > 0) }

    enum class Action { RECORD, MARK, DROP }

    data class Verdict(val action: Action, val droppedInPreviousWindow: Int)

    private data class Window(val start: Long, var count: Int, var dropped: Int)

    private val windows = HashMap<String, Window>()

    fun check(name: String): Verdict = synchronized(windows) {
        val now = clock()
        var carried = 0
        val w = windows[name]?.takeIf { now - it.start < windowMs } ?: run {
            carried = windows[name]?.dropped ?: 0
            Window(now, 0, 0).also { windows[name] = it }
        }
        w.count++
        val action = when {
            w.count <= limit -> Action.RECORD
            w.count == limit + 1 -> Action.MARK
            else -> { w.dropped++; Action.DROP }
        }
        Verdict(action, carried)
    }
}
