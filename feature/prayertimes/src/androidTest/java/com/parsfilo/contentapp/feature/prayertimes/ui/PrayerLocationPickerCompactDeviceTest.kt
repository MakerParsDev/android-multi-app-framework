package com.parsfilo.contentapp.feature.prayertimes.ui

import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.material3.Text
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.hasScrollToIndexAction
import androidx.compose.ui.test.hasSetTextAction
import androidx.compose.ui.test.junit4.v2.createComposeRule
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performScrollTo
import androidx.compose.ui.test.performScrollToIndex
import androidx.compose.ui.unit.dp
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import com.parsfilo.contentapp.core.designsystem.AppTheme
import com.parsfilo.contentapp.feature.prayertimes.R
import com.parsfilo.contentapp.feature.prayertimes.model.PrayerCity
import com.parsfilo.contentapp.feature.prayertimes.model.PrayerCountry
import com.parsfilo.contentapp.feature.prayertimes.model.PrayerDistrict
import org.junit.Assert.assertEquals
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith

/** A bounded compact-height viewport with an isolated synthetic banner and location list. */
@RunWith(AndroidJUnit4::class)
class PrayerLocationPickerCompactDeviceTest {
    @get:Rule val rule = createComposeRule()

    @Test fun compactPickerKeepsSearchResultsAndSaveReachable() {
        val context = InstrumentationRegistry.getInstrumentation().targetContext
        assertEquals("com.parsfilo.contentapp.feature.prayertimes.test", context.packageName)
        val country = PrayerCountry(1, "Fixture country", "Fixture country")
        val city = PrayerCity(2, 1, "Fixture city", "Fixture city")
        val districts = (1..12).map { PrayerDistrict(it, 2, "Fixture district $it", "Fixture district $it") }
        var state by mutableStateOf(
            PrayerLocationPickerUiState(
                selectedCountry = country,
                selectedCity = city,
                selectedDistrict = districts.first(),
                districts = districts,
                filteredDistricts = districts,
                step = LocationStep.DISTRICT,
            ),
        )
        var saved = 0
        rule.setContent {
            AppTheme(flavorName = "namazvakitleri") {
                Box(Modifier.fillMaxWidth().height(320.dp)) {
                    PrayerLocationPickerScreen(
                        appName = "Fixture",
                        uiState = state,
                        onBackClick = {},
                        onCountrySelected = {},
                        onCitySelected = {},
                        onDistrictSelected = { state = state.copy(selectedDistrict = it) },
                        onSave = { saved++ },
                        onStepSelected = {},
                        onSearchQueryChanged = { state = state.copy(searchQuery = it) },
                        content = {
                            Box(Modifier.fillMaxWidth().height(50.dp)) {
                                Text("Synthetic banner")
                            }
                        },
                    )
                }
            }
        }
        val target = districts.last()
        rule.onNode(hasScrollToIndexAction()).performScrollToIndex(districts.size)
        rule.onNodeWithText(target.nameTr).assertIsDisplayed().performClick()
        rule.runOnIdle { assertEquals(target, state.selectedDistrict) }
        rule.onNode(hasScrollToIndexAction()).performScrollToIndex(0)
        rule.onNode(hasSetTextAction()).performScrollTo().assertIsDisplayed()
        rule.onNodeWithText(context.getString(R.string.prayertimes_save_selection)).assertIsDisplayed().performClick()
        rule.runOnIdle { assertEquals(1, saved) }
    }
}
