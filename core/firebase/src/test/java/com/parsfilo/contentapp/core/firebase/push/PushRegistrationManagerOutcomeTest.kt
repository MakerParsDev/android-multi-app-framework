package com.parsfilo.contentapp.core.firebase.push

import android.content.Context
import com.google.firebase.crashlytics.FirebaseCrashlytics
import com.google.firebase.messaging.FirebaseMessaging
import com.parsfilo.contentapp.core.datastore.PreferencesDataSource
import com.parsfilo.contentapp.core.datastore.UserPreferencesData
import com.parsfilo.contentapp.core.firebase.ReleaseHealthOperation
import com.parsfilo.contentapp.core.firebase.ReleaseHealthTelemetry
import io.mockk.coEvery
import io.mockk.coVerify
import io.mockk.every
import io.mockk.mockk
import io.mockk.verify
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.flow.flowOf
import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.coroutines.test.runTest
import org.junit.Assert.assertEquals
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner

@OptIn(ExperimentalCoroutinesApi::class)
@RunWith(RobolectricTestRunner::class)
class PushRegistrationManagerOutcomeTest {
    @Test
    fun persistsEachFailureCategoryAndExactlyOneTerminalOutcome() = runTest {
        PushRegistrationOutcome.entries.forEach { outcome ->
            val context = mockk<Context>(relaxed = true)
            every { context.packageName } returns "com.example.synthetic"
            val preferences = mockk<PreferencesDataSource>(relaxed = true)
            val userData = mockk<UserPreferencesData>(relaxed = true)
            every { userData.adRuntimeTelemetry } returns mockk(relaxed = true)
            every { preferences.userData } returns flowOf(userData)
            coEvery { preferences.getOrCreateInstallationId() } returns "synthetic-installation"
            val sender = mockk<PushRegistrationSender>()
            coEvery { sender.send(any()) } returns outcome
            val telemetry = mockk<ReleaseHealthTelemetry>(relaxed = true)
            val manager = PushRegistrationManager(
                context = context,
                firebaseMessaging = mockk<FirebaseMessaging>(),
                preferencesDataSource = preferences,
                pushRegistrationSender = sender,
                crashlytics = mockk<FirebaseCrashlytics>(relaxed = true),
                releaseHealthTelemetry = telemetry,
                ioDispatcher = StandardTestDispatcher(testScheduler),
            )

            assertEquals(outcome.successful, manager.syncRegistration("unit_test", "synthetic-token", false))
            coVerify(exactly = 1) { sender.send(any()) }
            coVerify(exactly = 1) { preferences.markPushSyncAttempt("synthetic-token", any()) }
            if (outcome.successful) {
                coVerify(exactly = 1) { preferences.setPushSyncMeta("synthetic-token", any()) }
                coVerify(exactly = 0) { preferences.markPushSyncFailure(any(), any(), any()) }
            } else {
                coVerify(exactly = 0) { preferences.setPushSyncMeta(any(), any()) }
                coVerify(exactly = 1) {
                    preferences.markPushSyncFailure(
                        "send_failed:${outcome.failureCode}:unit_test",
                        "synthetic-token",
                        any(),
                    )
                }
            }
            verify(exactly = 1) { telemetry.attempt(ReleaseHealthOperation.PUSH_REGISTRATION) }
            verify(exactly = 1) { telemetry.result(ReleaseHealthOperation.PUSH_REGISTRATION, outcome.successful) }
        }
    }
}
