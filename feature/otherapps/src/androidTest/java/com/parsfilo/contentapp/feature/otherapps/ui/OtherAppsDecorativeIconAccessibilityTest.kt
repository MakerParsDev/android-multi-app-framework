package com.parsfilo.contentapp.feature.otherapps.ui

import android.graphics.Bitmap
import android.graphics.Color
import androidx.compose.ui.semantics.SemanticsProperties
import androidx.compose.ui.test.SemanticsMatcher
import androidx.compose.ui.test.assertHasClickAction
import androidx.compose.ui.test.junit4.v2.createComposeRule
import androidx.compose.ui.test.onNodeWithContentDescription
import androidx.compose.ui.test.onNodeWithText
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import com.parsfilo.contentapp.core.designsystem.AppTheme
import com.parsfilo.contentapp.feature.otherapps.R
import com.parsfilo.contentapp.feature.otherapps.model.OtherApp
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import java.io.File

/** TalkBack needs the app title and a named Install button, not a duplicate icon announcement. */
@RunWith(AndroidJUnit4::class)
class OtherAppsDecorativeIconAccessibilityTest {
    @get:Rule val rule = createComposeRule()

    @Test
    fun appIconDoesNotRepeatVisibleTitleWhileInstallRemainsNamedAndActionable() {
        val context = InstrumentationRegistry.getInstrumentation().targetContext
        val localIcon = File(context.cacheDir, "otherapps-a11y-icon.png")
        val bitmap = Bitmap.createBitmap(32, 32, Bitmap.Config.ARGB_8888)
        bitmap.eraseColor(Color.GREEN)
        localIcon.outputStream().use { bitmap.compress(Bitmap.CompressFormat.PNG, 100, it) }
        bitmap.recycle()
        val app = OtherApp(
            appName = "Yasin Suresi",
            packageName = "com.parsfilo.yasinsuresi",
            appIconUrl = localIcon.toURI().toString(),
        )
        rule.setContent {
            AppTheme(flavorName = "yasinsuresi") {
                AppItem(app = app, onClick = {})
            }
        }

        rule.waitUntil(timeoutMillis = 7_000) {
            rule.onAllNodes(
                SemanticsMatcher.keyIsDefined(SemanticsProperties.ProgressBarRangeInfo),
                useUnmergedTree = true,
            ).fetchSemanticsNodes().isEmpty()
        }
        val installLabel = context.getString(R.string.other_apps_install_named, app.appName)
        rule.onNodeWithText(app.appName).assertExists()
        rule.onNodeWithContentDescription(app.appName, useUnmergedTree = true)
            .assertDoesNotExist()
        rule.onNodeWithContentDescription(installLabel).assertHasClickAction()
    }
}
