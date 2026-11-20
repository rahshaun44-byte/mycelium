package com.quantumflex.sentinel

import org.junit.Assert.assertEquals
import org.junit.Test

class EventRateLimiterTest {

    private var now = 1_000L
    private val rl = EventRateLimiter(limit = 10, windowMs = 60_000L) { now }
    private fun burst(name: String, n: Int) = (1..n).map { rl.check(name) }

    @Test fun recordsUpToLimitThenMarksOnceThenDrops() {
        val v = burst("NAV", 15).map { it.action }
        assertEquals(List(10) { EventRateLimiter.Action.RECORD }, v.take(10))
        assertEquals(EventRateLimiter.Action.MARK, v[10])
        assertEquals(List(4) { EventRateLimiter.Action.DROP }, v.drop(11))
    }

    @Test fun namesAreIndependent() {
        burst("NAV", 50)
        assertEquals(EventRateLimiter.Action.RECORD, rl.check("REQUEST_REJECTED").action)
    }

    @Test fun suppressionNeverOutlastsTheWindow() {
        burst("NAV", 500)
        now += 59_999
        assertEquals(EventRateLimiter.Action.DROP, rl.check("NAV").action)
        now += 1
        assertEquals(EventRateLimiter.Action.RECORD, rl.check("NAV").action)
    }

    @Test fun continuousFloodStillRecordsLimitEveryWindow() {
        repeat(5) { window ->
            val actions = burst("NAV", 1000).map { it.action }
            assertEquals("window $window", 10, actions.count { it == EventRateLimiter.Action.RECORD })
            assertEquals("window $window", 1, actions.count { it == EventRateLimiter.Action.MARK })
            now += 60_000
        }
    }

    @Test fun exactDroppedCountIsReportedAfterRollover() {
        burst("NAV", 25)                      // 10 recorded, 1 marked, 14 dropped
        now += 60_000
        val first = rl.check("NAV")
        assertEquals(EventRateLimiter.Action.RECORD, first.action)
        assertEquals(14, first.droppedInPreviousWindow)
        assertEquals("reported once", 0, rl.check("NAV").droppedInPreviousWindow)
    }

    @Test fun nothingDroppedNothingReported() {
        burst("NAV", 5); now += 60_000
        assertEquals(0, rl.check("NAV").droppedInPreviousWindow)
    }
}
