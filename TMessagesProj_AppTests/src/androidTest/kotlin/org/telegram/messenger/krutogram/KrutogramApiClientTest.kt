package org.telegram.messenger.krutogram

import android.content.Context
import android.os.Build
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.junit.Assume.assumeTrue

@RunWith(AndroidJUnit4::class)
class KrutogramApiClientTest {
    private lateinit var context: Context
    private lateinit var preferences: android.content.SharedPreferences
    private lateinit var client: KrutogramApiClient

    @Before
    fun setUp() {
        context = InstrumentationRegistry.getInstrumentation().targetContext
        preferences = context.getSharedPreferences("krutogram_api", Context.MODE_PRIVATE)
        preferences.edit().clear().commit()
        client = KrutogramApiClient(context)
    }

    @After
    fun tearDown() {
        preferences.edit().clear().commit()
    }

    @Test
    fun acceptsHttpsRemoteServer() {
        client.setBaseUrl("https://api.example.com/")
        assertEquals("https://api.example.com", client.getBaseUrl())
    }

    @Test
    fun acceptsHttpLoopbackDevelopmentServer() {
        client.setBaseUrl("http://127.0.0.1:8000/")
        assertEquals("http://127.0.0.1:8000", client.getBaseUrl())

        client.setBaseUrl("http://localhost:8000")
        assertEquals("http://localhost:8000", client.getBaseUrl())
    }

    @Test
    fun rejectsCleartextRemoteServer() {
        val error = runCatching {
            client.setBaseUrl("http://api.example.com")
        }.exceptionOrNull()

        assertTrue(error is IllegalArgumentException)
    }

    @Test
    fun rejectedServerAddressDoesNotReplaceLastValidAddress() {
        client.setBaseUrl("https://api.example.com")

        val error = runCatching {
            client.setBaseUrl("http://api.example.com")
        }.exceptionOrNull()

        assertTrue(error is IllegalArgumentException)
        assertEquals("https://api.example.com", client.getBaseUrl())
    }

    @Test
    fun rejectsUnsupportedSchemesAndUrlComponents() {
        val invalidUrls = listOf(
            "ftp://api.example.com",
            "https://api.example.com/v1",
            "https://api.example.com?debug=true",
            "https://user:pass@api.example.com"
        )

        invalidUrls.forEach { value ->
            val error = runCatching { client.setBaseUrl(value) }.exceptionOrNull()
            assertTrue("Expected rejection for $value", error is IllegalArgumentException)
        }
    }

    @Test
    fun constructorRemovesLegacyPlaintextSessionToken() {
        preferences.edit().putString("session_token", "legacy-secret").commit()

        KrutogramApiClient(context)

        assertFalse(preferences.contains("session_token"))
        assertNull(preferences.getString("session_token", null))
    }

    @Test
    fun corruptEncryptedSessionIsRejectedAndCleared() {
        assumeTrue("Android Keystore AES-GCM requires API 23+", Build.VERSION.SDK_INT >= 23)
        preferences.edit()
            .putString("session_token_ciphertext", "not-valid-base64-ciphertext")
            .putString("session_token_iv", "not-valid-base64-iv")
            .commit()

        assertNull(client.getSessionToken())
        assertFalse(preferences.contains("session_token_ciphertext"))
        assertFalse(preferences.contains("session_token_iv"))
    }

    @Test
    fun clearingLocalSessionRemovesStoredTokenMaterial() {
        preferences.edit()
            .putString("session_token", "legacy-secret")
            .putString("session_token_ciphertext", "ciphertext")
            .putString("session_token_iv", "iv")
            .commit()

        client.clearLocalSession()

        assertFalse(preferences.contains("session_token"))
        assertFalse(preferences.contains("session_token_ciphertext"))
        assertFalse(preferences.contains("session_token_iv"))
    }
}
