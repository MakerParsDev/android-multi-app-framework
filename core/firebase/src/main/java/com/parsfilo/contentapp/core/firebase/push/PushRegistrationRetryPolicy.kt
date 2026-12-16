package com.parsfilo.contentapp.core.firebase.push

import kotlinx.coroutines.CancellationException
import java.io.IOException
import kotlin.random.Random

internal const val MAX_RETRY_COUNT = 1
private const val RETRY_DELAY_MIN_MS = 300L
private const val RETRY_DELAY_MAX_MS = 900L

internal fun shouldRetryPushRegistration(
    attempt: Int,
    statusCode: Int?,
    throwable: Throwable?,
): Boolean {
    if (attempt >= MAX_RETRY_COUNT) return false
    if (throwable is CancellationException) return false
    if (throwable != null) return throwable is IOException
    return statusCode != null && statusCode in 500..599
}

/** Classify only terminal send failures, without storing arbitrary error text. */
internal fun classifyPushRegistrationFailure(
    statusCode: Int?,
    throwable: Throwable?,
): PushRegistrationOutcome {
    if (throwable is CancellationException) throw throwable
    if (throwable is IOException) return PushRegistrationOutcome.NETWORK_ERROR
    if (throwable != null) return PushRegistrationOutcome.UNEXPECTED_ERROR
    return when (statusCode) {
        401, 403 -> PushRegistrationOutcome.HTTP_AUTH_REJECTED
        429 -> PushRegistrationOutcome.HTTP_RATE_LIMITED
        in 400..499 -> PushRegistrationOutcome.HTTP_CLIENT_ERROR
        in 500..599 -> PushRegistrationOutcome.HTTP_SERVER_ERROR
        null -> PushRegistrationOutcome.UNEXPECTED_ERROR
        else -> PushRegistrationOutcome.HTTP_UNEXPECTED_STATUS
    }
}

internal fun nextRetryDelayMillis(random: Random = Random.Default): Long =
    random.nextLong(from = RETRY_DELAY_MIN_MS, until = RETRY_DELAY_MAX_MS + 1)
