package com.parsfilo.contentapp.core.firebase.config

import android.os.Looper
import com.google.android.gms.tasks.Tasks
import com.google.firebase.remoteconfig.FirebaseRemoteConfig
import com.google.firebase.remoteconfig.FirebaseRemoteConfigValue
import com.parsfilo.contentapp.core.firebase.ReleaseHealthOperation
import com.parsfilo.contentapp.core.firebase.ReleaseHealthTelemetry
import com.parsfilo.contentapp.core.firebase.RuntimeObservability
import io.mockk.every
import io.mockk.mockk
import io.mockk.verify
import org.junit.Assert.assertEquals
import org.junit.Assert.assertSame
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.LooperMode
import java.net.UnknownHostException

@RunWith(RobolectricTestRunner::class)
@LooperMode(LooperMode.Mode.PAUSED)
class RemoteConfigRecoveryTest {
    private val config = mockk<FirebaseRemoteConfig>(relaxed = true)
    private val observability = mockk<RuntimeObservability>(relaxed = true)
    private val telemetry = mockk<ReleaseHealthTelemetry>(relaxed = true)
    private val manager = RemoteConfigManager(RuntimeEnvironment.getApplication(), config, observability, telemetry)

    @Test
    fun `failed refresh preserves default audio endpoint and later refresh can recover`() {
        val failure = UnknownHostException("isolated DNS failure")
        val staticValue = mockk<FirebaseRemoteConfigValue>()
        every { staticValue.source } returns FirebaseRemoteConfig.VALUE_SOURCE_STATIC
        every { config.getValue(EndpointsProvider.KEY_AUDIO_BASE_URL) } returns staticValue
        every { config.fetchAndActivate() } returnsMany listOf(
            Tasks.forException<Boolean>(failure),
            Tasks.forResult(true),
        )
        val endpoints = EndpointsProvider(manager)

        endpoints.prefetchAsync()
        shadowOf(Looper.getMainLooper()).idle()
        assertEquals(EndpointsProvider.DEFAULT_AUDIO_BASE_URL, endpoints.getAudioBaseUrl())

        val remoteValue = mockk<FirebaseRemoteConfigValue>()
        every { remoteValue.source } returns FirebaseRemoteConfig.VALUE_SOURCE_REMOTE
        every { remoteValue.asByteArray() } returns "https://example.invalid/audio".toByteArray()
        every { config.getValue(EndpointsProvider.KEY_AUDIO_BASE_URL) } returns remoteValue
        endpoints.prefetchAsync()
        shadowOf(Looper.getMainLooper()).idle()

        assertEquals("https://example.invalid/audio", endpoints.getAudioBaseUrl())
        verify(exactly = 2) { telemetry.attempt(ReleaseHealthOperation.REMOTE_CONFIG_FETCH) }
        verify(exactly = 1) { telemetry.result(ReleaseHealthOperation.REMOTE_CONFIG_FETCH, false) }
        verify(exactly = 1) { telemetry.result(ReleaseHealthOperation.REMOTE_CONFIG_FETCH, true) }
    }

    @Test
    fun `diagnostic failure does not suppress the original refresh failure callback`() {
        val failure = UnknownHostException("isolated DNS failure")
        every { config.fetchAndActivate() } returns Tasks.forException<Boolean>(failure)
        every { observability.recordFailure(any()) } throws IllegalStateException("diagnostics unavailable")
        var received: Throwable? = null

        manager.fetchAndActivateAsync(onFailure = { received = it })
        shadowOf(Looper.getMainLooper()).idle()

        assertSame(failure, received)
    }
}
