package com.parsfilo.contentapp.feature.auth.ui

import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.width
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.test.assertHeightIsAtLeast
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.click
import androidx.compose.ui.test.isDisplayed
import androidx.compose.ui.test.junit4.v2.createComposeRule
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performScrollTo
import androidx.compose.ui.test.performTouchInput
import androidx.compose.ui.unit.Density
import androidx.compose.ui.unit.dp
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import com.parsfilo.contentapp.core.designsystem.AppTheme
import com.parsfilo.contentapp.feature.auth.R
import org.junit.Assert.assertEquals
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith

@RunWith(AndroidJUnit4::class)
class AuthLargeTextAccessibilityTest {
    @get:Rule val rule = createComposeRule()

    @Test
    fun messagesSignInRemainsReachableInShortWindowAtTwoHundredPercentText() {
        verifySignInReachable(AuthPurpose.MESSAGES)
    }

    @Test
    fun subscriptionSignInRemainsReachableInShortWindowAtTwoHundredPercentText() {
        verifySignInReachable(AuthPurpose.SUBSCRIPTION)
    }

    private fun verifySignInReachable(purpose: AuthPurpose) {
        var signInRequests = 0
        rule.setContent {
            val density = LocalDensity.current.density
            CompositionLocalProvider(LocalDensity provides Density(density, 2f)) {
                AppTheme(flavorName = "kuran_kerim") {
                    Box(Modifier.width(360.dp).height(280.dp)) {
                        AuthScreen(
                            isLoading = false,
                            errorMessage = null,
                            onSignInClick = { signInRequests++ },
                            onErrorDismissed = {},
                            purpose = purpose,
                        )
                    }
                }
            }
        }
        val context = InstrumentationRegistry.getInstrumentation().targetContext
        val button = rule.onNodeWithText(context.getString(R.string.auth_sign_in_google))
        if (!button.isDisplayed()) button.performScrollTo()
        button.assertIsDisplayed().assertHeightIsAtLeast(48.dp).performTouchInput { click() }
        rule.runOnIdle { assertEquals(1, signInRequests) }
    }
}
