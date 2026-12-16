package com.parsfilo.contentapp.core.firebase.push

import kotlinx.coroutines.CancellationException
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertSame
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Test
import java.io.IOException

class PushRegistrationOutcomeTest {
    @Test
    fun terminalHttpFailuresUseBoundedCategories() {
        val cases = mapOf(
            301 to PushRegistrationOutcome.HTTP_UNEXPECTED_STATUS,
            400 to PushRegistrationOutcome.HTTP_CLIENT_ERROR,
            401 to PushRegistrationOutcome.HTTP_AUTH_REJECTED,
            403 to PushRegistrationOutcome.HTTP_AUTH_REJECTED,
            404 to PushRegistrationOutcome.HTTP_CLIENT_ERROR,
            429 to PushRegistrationOutcome.HTTP_RATE_LIMITED,
            499 to PushRegistrationOutcome.HTTP_CLIENT_ERROR,
            500 to PushRegistrationOutcome.HTTP_SERVER_ERROR,
            599 to PushRegistrationOutcome.HTTP_SERVER_ERROR,
            600 to PushRegistrationOutcome.HTTP_UNEXPECTED_STATUS,
        )
        cases.forEach { (status, expected) ->
            assertEquals(expected, classifyPushRegistrationFailure(status, null))
        }
    }

    @Test
    fun failuresNeverContainProviderExceptionText() {
        assertEquals(
            PushRegistrationOutcome.NETWORK_ERROR,
            classifyPushRegistrationFailure(null, IOException("private")),
        )
        assertEquals(
            PushRegistrationOutcome.UNEXPECTED_ERROR,
            classifyPushRegistrationFailure(null, IllegalStateException("private")),
        )
        assertEquals(PushRegistrationOutcome.UNEXPECTED_ERROR, classifyPushRegistrationFailure(null, null))
        assertTrue(PushRegistrationOutcome.SUCCESS.successful)
        val failures = PushRegistrationOutcome.entries.filterNot { it.successful }
        assertEquals(PushRegistrationOutcome.entries.size - 1, failures.size)
        assertEquals(failures.size, failures.map { it.failureCode }.toSet().size)
        failures.forEach { assertFalse(it.failureCode.orEmpty().contains("private")) }
    }

    @Test
    fun cancellationPropagates() {
        val cancellation = CancellationException("cancelled")
        try {
            classifyPushRegistrationFailure(null, cancellation)
            fail("Cancellation was swallowed")
        } catch (actual: CancellationException) {
            assertSame(cancellation, actual)
        }
    }
}
