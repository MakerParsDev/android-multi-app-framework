package com.parsfilo.contentapp.core.firebase.push

interface PushRegistrationSender {
    suspend fun send(payload: PushRegistrationPayload): PushRegistrationOutcome
}

/** Bounded diagnostic codes; never carry provider payloads or identifiers. */
enum class PushRegistrationOutcome(val failureCode: String?) {
    SUCCESS(null),
    MISSING_URL("missing_url"),
    APP_CHECK_UNAVAILABLE("app_check_unavailable"),
    HTTP_AUTH_REJECTED("http_auth_rejected"),
    HTTP_RATE_LIMITED("http_rate_limited"),
    HTTP_CLIENT_ERROR("http_client_error"),
    HTTP_SERVER_ERROR("http_server_error"),
    HTTP_UNEXPECTED_STATUS("http_unexpected_status"),
    NETWORK_ERROR("network_error"),
    UNEXPECTED_ERROR("unexpected_error");

    val successful: Boolean get() = failureCode == null
}
