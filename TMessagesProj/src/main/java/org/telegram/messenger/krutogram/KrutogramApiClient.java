package org.telegram.messenger.krutogram;

import android.content.Context;
import android.content.SharedPreferences;
import android.os.Build;
import android.os.Handler;
import android.os.Looper;
import android.security.keystore.KeyGenParameterSpec;
import android.security.keystore.KeyProperties;

import org.json.JSONException;
import org.json.JSONObject;

import java.io.BufferedReader;
import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.security.KeyStore;
import javax.crypto.Cipher;
import javax.crypto.KeyGenerator;
import javax.crypto.SecretKey;
import javax.crypto.spec.GCMParameterSpec;
import android.util.Base64;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.ConcurrentHashMap;
import java.util.Map;
import okhttp3.OkHttpClient;
import okhttp3.Request;
import okhttp3.Response;
import okhttp3.WebSocket;
import okhttp3.WebSocketListener;

/**
 * Small native HTTP client for the Krutogram FastAPI auth API.
 *
 * Current backend contract:
 *   POST /auth/register { country_calling_code, code, password }
 *   POST /auth/login    { account_number, password }
 *   GET  /meta/countries
 *   GET  /health
 *
 * This client does not store passwords. Opaque server-issued session tokens
 * are encrypted with Android Keystore on API 23+ and kept in memory only on
 * older Android versions. The backend must still issue and revoke sessions.
 */
public final class KrutogramApiClient {
    private static final String PREFS = "krutogram_api";
    private static final String KEY_BASE_URL = "base_url";
    private static final String KEY_SESSION_TOKEN_CIPHERTEXT = "session_token_ciphertext";
    private static final String KEY_SESSION_TOKEN_IV = "session_token_iv";
    private static final String LEGACY_PLAINTEXT_TOKEN_KEY = "session_token";
    private static final String KEYSTORE_ALIAS = "krutogram_session_aes";
    private static final String ANDROID_KEYSTORE = "AndroidKeyStore";
    private static final String AES_TRANSFORMATION = "AES/GCM/NoPadding";
    private volatile String inMemorySessionToken;
    private static final String DEFAULT_BASE_URL = "http://127.0.0.1:8000";
    private static final int CONNECT_TIMEOUT_MS = 10000;
    private static final int READ_TIMEOUT_MS = 15000;
    private static final int MAX_RESPONSE_BYTES = 1024 * 1024;
    private static final long MAX_ATTACHMENT_BYTES = 20L * 1024L * 1024L;

    private static final ExecutorService EXECUTOR = Executors.newSingleThreadExecutor();
    private static final OkHttpClient SOCKET_CLIENT = new OkHttpClient.Builder().pingInterval(25, java.util.concurrent.TimeUnit.SECONDS).build();
    private final Map<String, WebSocket> chatSockets = new ConcurrentHashMap<>();
    private static final Handler MAIN = new Handler(Looper.getMainLooper());

    private final SharedPreferences preferences;

    public interface Callback<T> {
        void onSuccess(T value);
        void onError(ApiException error);
    }

    public static final class Account {
        public final String accountNumber;
        public final String displayName;
        public final boolean hasSession;

        private Account(JSONObject json, boolean hasSession) throws JSONException {
            accountNumber = json.getString("account_number");
            displayName = json.optString("display_name", "");
            this.hasSession = hasSession;
        }
    }

    public static final class ApiException extends Exception {
        public final int httpStatus;

        ApiException(String message, int httpStatus) {
            super(message);
            this.httpStatus = httpStatus;
        }

        ApiException(String message, int httpStatus, Throwable cause) {
            super(message, cause);
            this.httpStatus = httpStatus;
        }
    }

    public KrutogramApiClient(Context context) {
        preferences = context.getApplicationContext()
                .getSharedPreferences(PREFS, Context.MODE_PRIVATE);
        // Remove tokens written by the earlier plaintext implementation.
        preferences.edit().remove(LEGACY_PLAINTEXT_TOKEN_KEY).apply();
    }

    public String getBaseUrl() {
        return preferences.getString(KEY_BASE_URL, DEFAULT_BASE_URL);
    }

    /** Returns the opaque server-issued token, or null before session support is enabled. */
    public String getSessionToken() {
        if (inMemorySessionToken != null) return inMemorySessionToken;
        if (Build.VERSION.SDK_INT < 23) return null;
        String ciphertext = preferences.getString(KEY_SESSION_TOKEN_CIPHERTEXT, null);
        String iv = preferences.getString(KEY_SESSION_TOKEN_IV, null);
        if (ciphertext == null || iv == null) return null;
        try {
            Cipher cipher = Cipher.getInstance(AES_TRANSFORMATION);
            cipher.init(Cipher.DECRYPT_MODE, getOrCreateSessionKey(),
                    new GCMParameterSpec(128, Base64.decode(iv, Base64.NO_WRAP)));
            String token = new String(cipher.doFinal(
                    Base64.decode(ciphertext, Base64.NO_WRAP)), StandardCharsets.UTF_8);
            inMemorySessionToken = token;
            return token;
        } catch (Exception error) {
            // A corrupt or unavailable encrypted session must never be sent.
            clearLocalSession();
            return null;
        }
    }

    private void storeSessionToken(String token) {
        if (token == null || token.isEmpty()) return;
        inMemorySessionToken = token;
        if (Build.VERSION.SDK_INT < 23) return; // No plaintext persistence on API 21-22.
        try {
            Cipher cipher = Cipher.getInstance(AES_TRANSFORMATION);
            cipher.init(Cipher.ENCRYPT_MODE, getOrCreateSessionKey());
            byte[] ciphertext = cipher.doFinal(token.getBytes(StandardCharsets.UTF_8));
            preferences.edit()
                    .putString(KEY_SESSION_TOKEN_CIPHERTEXT,
                            Base64.encodeToString(ciphertext, Base64.NO_WRAP))
                    .putString(KEY_SESSION_TOKEN_IV,
                            Base64.encodeToString(cipher.getIV(), Base64.NO_WRAP))
                    .remove(LEGACY_PLAINTEXT_TOKEN_KEY)
                    .apply();
        } catch (Exception error) {
            // Keep the token in memory only if device keystore encryption fails.
            preferences.edit().remove(KEY_SESSION_TOKEN_CIPHERTEXT)
                    .remove(KEY_SESSION_TOKEN_IV).remove(LEGACY_PLAINTEXT_TOKEN_KEY).apply();
        }
    }

    private SecretKey getOrCreateSessionKey() throws Exception {
        KeyStore keyStore = KeyStore.getInstance(ANDROID_KEYSTORE);
        keyStore.load(null);
        java.security.Key existing = keyStore.getKey(KEYSTORE_ALIAS, null);
        if (existing instanceof SecretKey) return (SecretKey) existing;
        KeyGenerator generator = KeyGenerator.getInstance(
                KeyProperties.KEY_ALGORITHM_AES, ANDROID_KEYSTORE);
        generator.init(new KeyGenParameterSpec.Builder(KEYSTORE_ALIAS,
                KeyProperties.PURPOSE_ENCRYPT | KeyProperties.PURPOSE_DECRYPT)
                .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                .setRandomizedEncryptionRequired(true)
                .build());
        return generator.generateKey();
    }

    /** Clears the local token. Server-side revocation must also be implemented. */
    public void clearLocalSession() {
        disconnectAllChatSockets();
        inMemorySessionToken = null;
        preferences.edit().remove(KEY_SESSION_TOKEN_CIPHERTEXT)
                .remove(KEY_SESSION_TOKEN_IV)
                .remove(LEGACY_PLAINTEXT_TOKEN_KEY).apply();
    }

    /**
     * HTTP is accepted only for loopback development on the same device.
     * Any non-local server must use HTTPS.
     */
    public void setBaseUrl(String value) {
        if (value == null) {
            throw new IllegalArgumentException("Адрес сервера не указан.");
        }
        String normalized = value.trim();
        while (normalized.endsWith("/")) {
            normalized = normalized.substring(0, normalized.length() - 1);
        }
        try {
            URL url = new URL(normalized);
            String scheme = url.getProtocol();
            String host = url.getHost();
            boolean loopback = "localhost".equalsIgnoreCase(host)
                    || "127.0.0.1".equals(host)
                    || "::1".equals(host)
                    || "[::1]".equals(host);
            if (!"https".equalsIgnoreCase(scheme)
                    && !("http".equalsIgnoreCase(scheme) && loopback)) {
                throw new IllegalArgumentException(
                        "Для удалённого сервера требуется HTTPS. HTTP разрешён только для localhost.");
            }
            if (url.getUserInfo() != null || url.getQuery() != null || url.getRef() != null
                    || (url.getPath() != null && !url.getPath().isEmpty()
                    && !"/".equals(url.getPath()))) {
                throw new IllegalArgumentException("Укажите только адрес сервера, без пути и параметров.");
            }
            preferences.edit().putString(KEY_BASE_URL, normalized).apply();
        } catch (IOException error) {
            throw new IllegalArgumentException("Некорректный адрес сервера.", error);
        }
    }

    public void checkHealth(Callback<JSONObject> callback) {
        execute("GET", "/health", null, callback);
    }

    /** Loads the server-maintained complete country/calling-code catalogue. */
    public void getCountries(Callback<org.json.JSONArray> callback) {
        if (callback == null) return;
        execute("GET", "/meta/countries", null, new Callback<JSONObject>() {
            @Override
            public void onSuccess(JSONObject result) {
                if (!result.optBoolean("success", false)) {
                    deliverError(callback, result.optString(
                            "message", "Не удалось загрузить список стран."));
                    return;
                }
                org.json.JSONArray countries = result.optJSONArray("countries");
                if (countries == null || countries.length() == 0) {
                    deliverError(callback, "Сервер вернул пустой список стран.");
                    return;
                }
                callback.onSuccess(countries);
            }

            @Override
            public void onError(ApiException error) {
                callback.onError(error);
            }
        });
    }

    private static String getDeviceLabel() {
        String manufacturer = Build.MANUFACTURER == null ? "" : Build.MANUFACTURER.trim();
        String model = Build.MODEL == null ? "Android" : Build.MODEL.trim();
        String label = (manufacturer + " " + model).trim();
        return label.isEmpty() ? "Android" : label.substring(0, Math.min(80, label.length()));
    }

    public void register(String countryCallingCode, String code, String password,
                         Callback<Account> callback) {
        if (isBlank(countryCallingCode) || !countryCallingCode.trim().matches("\\+[1-9][0-9]{0,2}") || isBlank(code) || password == null || password.length() < 8) {
            deliverError(callback, "Выбери международный код страны, введи код подтверждения и пароль (минимум 8 символов).");
            return;
        }
        JSONObject body = new JSONObject();
        try {
            body.put("country_calling_code", countryCallingCode.trim());
            body.put("code", code.trim());
            body.put("password", password);
            body.put("device_label", getDeviceLabel());
        } catch (JSONException impossible) {
            deliverError(callback, "Не удалось подготовить запрос.");
            return;
        }
        executeAccount("/auth/register", body, callback);
    }

    public void login(String accountNumber, String password, Callback<Account> callback) {
        if (isBlank(accountNumber) || !accountNumber.trim().matches("\\+[1-9][0-9]{5,14}") || password == null || password.isEmpty()) {
            deliverError(callback, "Введи номер аккаунта и пароль.");
            return;
        }
        JSONObject body = new JSONObject();
        try {
            body.put("account_number", accountNumber.trim());
            body.put("password", password);
            body.put("device_label", getDeviceLabel());
        } catch (JSONException impossible) {
            deliverError(callback, "Не удалось подготовить запрос.");
            return;
        }
        executeAccount("/auth/login", body, callback);
    }

    /** Fetches the profile belonging to the currently stored server session. */
    public void getCurrentAccount(Callback<Account> callback) {
        if (callback == null) return;
        if (getSessionToken() == null) {
            deliverError(callback, "Нет активной сессии Krutogram.");
            return;
        }
        execute("GET", "/auth/me", null, new Callback<JSONObject>() {
            @Override
            public void onSuccess(JSONObject result) {
                final Account account;
                try {
                    JSONObject accountJson = result.optJSONObject("account");
                    if (accountJson == null) accountJson = result;
                    String number = accountJson.optString("account_number", "");
                    if (isBlank(number)) {
                        deliverError(callback, "Сервер вернул профиль без номера аккаунта.");
                        return;
                    }
                    account = new Account(accountJson, true);
                } catch (JSONException error) {
                    deliverError(callback, "Не удалось прочитать профиль Krutogram.");
                    return;
                }
                callback.onSuccess(account);
            }

            @Override
            public void onError(ApiException error) {
                if (callback != null) callback.onError(error);
            }
        });
    }

    /** Lists active sessions for the signed-in account. Token values are never returned. */
    public void getSessions(Callback<org.json.JSONArray> callback) {
        if (callback == null) return;
        if (getSessionToken() == null) {
            deliverError(callback, "Нет активной сессии Krutogram.");
            return;
        }
        execute("GET", "/auth/sessions", null, new Callback<JSONObject>() {
            @Override
            public void onSuccess(JSONObject result) {
                if (!result.optBoolean("success", false)) {
                    deliverError(callback, result.optString(
                            "message", "Сервер не подтвердил получение списка сессий."));
                    return;
                }
                org.json.JSONArray sessions = result.optJSONArray("sessions");
                if (sessions == null) {
                    deliverError(callback, "Сервер вернул список сессий в неизвестном формате.");
                    return;
                }
                callback.onSuccess(sessions);
            }

            @Override
            public void onError(ApiException error) {
                if (callback != null) callback.onError(error);
            }
        });
    }

    /** Revokes another session after the server verifies that it belongs to this account. */
    public void revokeSession(String sessionId, Callback<JSONObject> callback) {
        if (callback == null) return;
        if (getSessionToken() == null) {
            deliverError(callback, "Нет активной сессии Krutogram.");
            return;
        }
        if (isBlank(sessionId) || sessionId.length() > 128
                || !sessionId.matches("[A-Za-z0-9_-]+")) {
            deliverError(callback, "Некорректный идентификатор сессии.");
            return;
        }
        execute("DELETE", "/auth/sessions/" + sessionId, null, new Callback<JSONObject>() {
            @Override
            public void onSuccess(JSONObject result) {
                if (!result.optBoolean("success", false)) {
                    deliverError(callback, result.optString(
                            "message", "Сервер не подтвердил отзыв сессии."));
                    return;
                }
                callback.onSuccess(result);
            }

            @Override
            public void onError(ApiException error) {
                if (callback != null) callback.onError(error);
            }
        });
    }

    /**
     * Revokes the current session on the server before clearing its local token.
     * If the network fails, the token is retained so the user can retry.
     */
    public void logout(Callback<JSONObject> callback) {
        if (callback == null) return;
        if (getSessionToken() == null) {
            deliverError(callback, "Нет активной сессии Krutogram.");
            return;
        }
        execute("POST", "/auth/logout", null, new Callback<JSONObject>() {
            @Override
            public void onSuccess(JSONObject result) {
                if (!result.optBoolean("success", false)) {
                    deliverError(callback, result.optString(
                            "message", "Сервер не подтвердил выход из аккаунта."));
                    return;
                }
                clearLocalSession();
                if (callback != null) callback.onSuccess(result);
            }

            @Override
            public void onError(ApiException error) {
                if (callback != null) callback.onError(error);
            }
        });
    }

    /** Creates or returns a private chat with an existing Krutogram account. */
    public void createPrivateChat(String peerAccountNumber, Callback<JSONObject> callback) {
        if (callback == null) return;
        if (getSessionToken() == null) {
            deliverError(callback, "Нет активной сессии Krutogram.");
            return;
        }
        if (isBlank(peerAccountNumber)
                || !peerAccountNumber.trim().matches("\\+[1-9][0-9]{10,12}")) {
            deliverError(callback, "Некорректный номер аккаунта.");
            return;
        }
        JSONObject body = new JSONObject();
        try {
            body.put("peer_account_number", peerAccountNumber.trim());
        } catch (JSONException impossible) {
            deliverError(callback, "Не удалось подготовить запрос.");
            return;
        }
        execute("POST", "/chats", body, callback);
    }

    /** Loads the current account's chat list. */
    public void getChats(Callback<JSONObject> callback) {
        if (callback == null) return;
        if (getSessionToken() == null) {
            deliverError(callback, "Нет активной сессии Krutogram.");
            return;
        }
        execute("GET", "/chats", null, callback);
    }

    /** Loads a page of messages. The server enforces chat membership. */
    public void getMessages(String chatId, int limit, Long before,
                            Callback<JSONObject> callback) {
        if (callback == null) return;
        if (getSessionToken() == null) {
            deliverError(callback, "Нет активной сессии Krutogram.");
            return;
        }
        if (isBlank(chatId) || chatId.length() > 64
                || !chatId.matches("[A-Za-z0-9_-]+")) {
            deliverError(callback, "Некорректный идентификатор чата.");
            return;
        }
        int safeLimit = Math.max(1, Math.min(limit, 100));
        String path = "/chats/" + chatId + "/messages?limit=" + safeLimit;
        if (before != null && before > 0) path += "&before=" + before;
        execute("GET", path, null, callback);
    }

    /** Sends a text message to a chat. */
    public void sendMessage(String chatId, String message,
                            Callback<JSONObject> callback) {
        if (callback == null) return;
        if (getSessionToken() == null) {
            deliverError(callback, "Нет активной сессии Krutogram.");
            return;
        }
        if (isBlank(chatId) || chatId.length() > 64
                || !chatId.matches("[A-Za-z0-9_-]+")) {
            deliverError(callback, "Некорректный идентификатор чата.");
            return;
        }
        if (isBlank(message) || message.trim().length() > 4096) {
            deliverError(callback, "Сообщение должно содержать от 1 до 4096 символов.");
            return;
        }
        JSONObject body = new JSONObject();
        try {
            body.put("body", message.trim());
        } catch (JSONException impossible) {
            deliverError(callback, "Не удалось подготовить сообщение.");
            return;
        }
        execute("POST", "/chats/" + chatId + "/messages", body, callback);
    }


    /** Loads Stars and Gram balances plus recent ledger entries. */
    public void getWallet(Callback<JSONObject> callback) {
        if (callback == null) return;
        if (getSessionToken() == null) {
            deliverError(callback, "Нет активной сессии Krutogram.");
            return;
        }
        execute("GET", "/wallet", null, callback);
    }

    /** Transfers Stars or Gram to another Krutogram account. */
    public void transferCurrency(String recipientAccountNumber, String currency, long amount,
                                 Callback<JSONObject> callback) {
        if (callback == null) return;
        if (getSessionToken() == null) {
            deliverError(callback, "Нет активной сессии Krutogram.");
            return;
        }
        if (isBlank(recipientAccountNumber)
                || !recipientAccountNumber.trim().matches("\\+[1-9][0-9]{10,12}")
                || (!"STARS".equalsIgnoreCase(currency) && !"GRAM".equalsIgnoreCase(currency))
                || amount <= 0) {
            deliverError(callback, "Проверь номер получателя, валюту и сумму перевода.");
            return;
        }
        JSONObject body = new JSONObject();
        try {
            body.put("recipient_account_number", recipientAccountNumber.trim());
            body.put("currency", currency.trim().toUpperCase(java.util.Locale.US));
            body.put("amount", amount);
        } catch (JSONException impossible) {
            deliverError(callback, "Не удалось подготовить перевод.");
            return;
        }
        execute("POST", "/wallet/transfer", body, callback);
    }

    /** Loads the server-authoritative gift catalogue. */
    public void getGiftCatalog(Callback<JSONObject> callback) {
        if (callback == null) return;
        execute("GET", "/gifts/catalog", null, callback);
    }

    /** Sends a gift purchased with Stars. */
    public void sendGift(String recipientAccountNumber, String giftType, String message,
                         Callback<JSONObject> callback) {
        if (callback == null) return;
        if (getSessionToken() == null) {
            deliverError(callback, "Нет активной сессии Krutogram.");
            return;
        }
        if (isBlank(recipientAccountNumber)
                || !recipientAccountNumber.trim().matches("\\+[1-9][0-9]{10,12}")
                || isBlank(giftType) || giftType.length() > 32
                || (message != null && message.length() > 256)) {
            deliverError(callback, "Проверь получателя, подарок и подпись.");
            return;
        }
        JSONObject body = new JSONObject();
        try {
            body.put("recipient_account_number", recipientAccountNumber.trim());
            body.put("gift_type", giftType.trim());
            body.put("message", message == null ? "" : message);
        } catch (JSONException impossible) {
            deliverError(callback, "Не удалось подготовить подарок.");
            return;
        }
        execute("POST", "/gifts/send", body, callback);
    }

    public void getGifts(Callback<JSONObject> callback) {
        if (callback == null) return;
        if (getSessionToken() == null) {
            deliverError(callback, "Нет активной сессии Krutogram.");
            return;
        }
        execute("GET", "/gifts", null, callback);
    }

    public void getNfts(Callback<JSONObject> callback) {
        if (callback == null) return;
        if (getSessionToken() == null) {
            deliverError(callback, "Нет активной сессии Krutogram.");
            return;
        }
        execute("GET", "/nfts", null, callback);
    }

    public void transferNft(String nftId, String recipientAccountNumber,
                            Callback<JSONObject> callback) {
        if (callback == null) return;
        if (getSessionToken() == null) {
            deliverError(callback, "Нет активной сессии Krutogram.");
            return;
        }
        if (isBlank(nftId) || nftId.length() > 64
                || !nftId.matches("[A-Za-z0-9_-]+")
                || isBlank(recipientAccountNumber)
                || !recipientAccountNumber.trim().matches("\\+[1-9][0-9]{10,12}")) {
            deliverError(callback, "Проверь NFT и номер получателя.");
            return;
        }
        JSONObject body = new JSONObject();
        try {
            body.put("recipient_account_number", recipientAccountNumber.trim());
        } catch (JSONException impossible) {
            deliverError(callback, "Не удалось подготовить передачу NFT.");
            return;
        }
        execute("POST", "/nfts/" + nftId + "/transfer", body, callback);
    }


    /** Loads the current Stars balance and the last 50 ledger entries. */
    public void getWallet(Callback<JSONObject> callback) {
        if (callback == null) return;
        if (isBlank(getSessionToken())) {
            deliverError(callback, "Сначала войдите в Krutogram.");
            return;
        }
        execute("GET", "/wallet", null, callback);
    }

    /** Loads the server-authoritative gift catalogue. */
    public void getGiftCatalog(Callback<JSONObject> callback) {
        if (callback == null) return;
        execute("GET", "/gifts/catalog", null, callback);
    }

    /** Loads collectible gifts owned by the current account. */
    public void getCollectibles(Callback<JSONObject> callback) {
        if (callback == null) return;
        if (isBlank(getSessionToken())) {
            deliverError(callback, "Сначала войдите в Krutogram.");
            return;
        }
        execute("GET", "/collectibles", null, callback);
    }

    /** Sends a Stars gift into a chat; the server charges the sender and assigns ownership. */
    public void sendGift(String chatId, String giftId, String recipientAccountNumber,
                         String message, Callback<JSONObject> callback) {
        if (callback == null) return;
        if (isBlank(getSessionToken())) {
            deliverError(callback, "Сначала войдите в Krutogram.");
            return;
        }
        if (!isValidChatId(chatId) || isBlank(giftId) || !giftId.matches("[a-z0-9_-]{1,64}")) {
            deliverError(callback, "Некорректный чат или идентификатор подарка.");
            return;
        }
        String recipient = recipientAccountNumber == null ? "" : recipientAccountNumber.trim();
        if (!recipient.isEmpty() && !recipient.matches("\\+[1-9][0-9]{10,12}")) {
            deliverError(callback, "Некорректный номер получателя.");
            return;
        }
        String safeMessage = message == null ? "" : message.trim();
        if (safeMessage.length() > 500) {
            deliverError(callback, "Подпись подарка не должна превышать 500 символов.");
            return;
        }
        JSONObject body = new JSONObject();
        try {
            body.put("gift_id", giftId);
            if (!recipient.isEmpty()) body.put("recipient_account_number", recipient);
            body.put("message", safeMessage);
        } catch (JSONException impossible) {
            deliverError(callback, "Не удалось подготовить подарок.");
            return;
        }
        execute("POST", "/chats/" + chatId + "/gifts", body, callback);
    }

    /** Transfers a collectible owned by the current account to another Krutogram user. */
    public void transferCollectible(String instanceId, String recipientAccountNumber,
                                    Callback<JSONObject> callback) {
        if (callback == null) return;
        if (isBlank(getSessionToken())) {
            deliverError(callback, "Сначала войдите в Krutogram.");
            return;
        }
        if (instanceId == null || !instanceId.matches("[A-Fa-f0-9]{32}")
                || isBlank(recipientAccountNumber)
                || !recipientAccountNumber.trim().matches("\\+[1-9][0-9]{10,12}")) {
            deliverError(callback, "Проверьте предмет и номер получателя.");
            return;
        }
        JSONObject body = new JSONObject();
        try {
            body.put("recipient_account_number", recipientAccountNumber.trim());
        } catch (JSONException impossible) {
            deliverError(callback, "Не удалось подготовить передачу предмета.");
            return;
        }
        execute("POST", "/collectibles/" + instanceId + "/transfer", body, callback);
    }

    /** Uploads an image or document as a chat message with an optional caption. */
    public void uploadAttachment(String chatId, File file, String caption,
                                 Callback<JSONObject> callback) {
        if (callback == null) return;
        if (getSessionToken() == null) {
            deliverError(callback, "Нет активной сессии Krutogram.");
            return;
        }
        if (!isValidChatId(chatId) || file == null || !file.isFile()
                || file.length() < 1 || file.length() > MAX_ATTACHMENT_BYTES) {
            deliverError(callback, "Проверь чат и файл: размер должен быть от 1 байта до 20 МБ.");
            return;
        }
        String safeCaption = caption == null ? "" : caption.trim();
        if (safeCaption.length() > 4096) {
            deliverError(callback, "Подпись не должна превышать 4096 символов.");
            return;
        }
        EXECUTOR.execute(() -> {
            HttpURLConnection connection = null;
            try {
                String boundary = "----Krutogram" + java.util.UUID.randomUUID().toString().replace("-", "");
                URL url = new URL(getBaseUrl() + "/chats/" + chatId + "/attachments");
                connection = (HttpURLConnection) url.openConnection();
                connection.setRequestMethod("POST");
                connection.setInstanceFollowRedirects(false);
                connection.setConnectTimeout(CONNECT_TIMEOUT_MS);
                connection.setReadTimeout(READ_TIMEOUT_MS);
                connection.setDoOutput(true);
                connection.setUseCaches(false);
                connection.setRequestProperty("Accept", "application/json");
                connection.setRequestProperty("Authorization", "Bearer " + getSessionToken());
                connection.setRequestProperty("Content-Type", "multipart/form-data; boundary=" + boundary);
                connection.setChunkedStreamingMode(64 * 1024);

                try (OutputStream output = connection.getOutputStream()) {
                    String captionPart = "--" + boundary + "\r\n"
                            + "Content-Disposition: form-data; name=\"caption\"\r\n"
                            + "Content-Type: text/plain; charset=utf-8\r\n\r\n"
                            + safeCaption + "\r\n";
                    output.write(captionPart.getBytes(StandardCharsets.UTF_8));

                    String fileName = file.getName().replace("\"", "_")
                            .replace("\r", "_").replace("\n", "_");
                    String filePart = "--" + boundary + "\r\n"
                            + "Content-Disposition: form-data; name=\"file\"; filename=\"" + fileName + "\"\r\n"
                            + "Content-Type: " + guessAttachmentMimeType(fileName) + "\r\n\r\n";
                    output.write(filePart.getBytes(StandardCharsets.UTF_8));
                    try (InputStream input = new FileInputStream(file)) {
                        byte[] buffer = new byte[64 * 1024];
                        int count;
                        while ((count = input.read(buffer)) != -1) output.write(buffer, 0, count);
                    }
                    output.write(("\r\n--" + boundary + "--\r\n").getBytes(StandardCharsets.UTF_8));
                }

                int status = connection.getResponseCode();
                InputStream stream = status >= 200 && status < 300
                        ? connection.getInputStream() : connection.getErrorStream();
                String responseText = readLimited(stream);
                JSONObject response = responseText.isEmpty()
                        ? new JSONObject() : new JSONObject(responseText);
                if (status < 200 || status >= 300) {
                    if (status == HttpURLConnection.HTTP_UNAUTHORIZED) clearLocalSession();
                    String message = response.optString("detail",
                            response.optString("message", "Не удалось отправить файл."));
                    postError(callback, new ApiException(message, status));
                } else {
                    postSuccess(callback, response);
                }
            } catch (Exception error) {
                postError(callback, new ApiException("Не удалось отправить файл в Krutogram.", -1, error));
            } finally {
                if (connection != null) connection.disconnect();
            }
        });
    }

    /** Downloads an attachment only after the server confirms chat membership. */
    public void downloadAttachment(String chatId, String attachmentId, File destination,
                                   Callback<File> callback) {
        if (callback == null) return;
        if (getSessionToken() == null) {
            deliverError(callback, "Нет активной сессии Krutogram.");
            return;
        }
        if (!isValidChatId(chatId) || attachmentId == null
                || !attachmentId.matches("[A-Fa-f0-9]{32}") || destination == null) {
            deliverError(callback, "Некорректные параметры загрузки файла.");
            return;
        }
        EXECUTOR.execute(() -> {
            HttpURLConnection connection = null;
            File temporary = null;
            try {
                File parent = destination.getAbsoluteFile().getParentFile();
                if (parent != null && !parent.isDirectory() && !parent.mkdirs()) {
                    throw new IOException("Не удалось создать папку для файла.");
                }
                temporary = new File(destination.getAbsolutePath() + ".part-"
                        + java.util.UUID.randomUUID().toString().replace("-", ""));
                URL url = new URL(getBaseUrl() + "/chats/" + chatId
                        + "/attachments/" + attachmentId);
                connection = (HttpURLConnection) url.openConnection();
                connection.setRequestMethod("GET");
                connection.setInstanceFollowRedirects(false);
                connection.setConnectTimeout(CONNECT_TIMEOUT_MS);
                connection.setReadTimeout(READ_TIMEOUT_MS);
                connection.setUseCaches(false);
                connection.setRequestProperty("Authorization", "Bearer " + getSessionToken());
                int status = connection.getResponseCode();
                if (status < 200 || status >= 300) {
                    String errorText = readLimited(connection.getErrorStream());
                    JSONObject errorJson = errorText.isEmpty()
                            ? new JSONObject() : new JSONObject(errorText);
                    if (status == HttpURLConnection.HTTP_UNAUTHORIZED) clearLocalSession();
                    String message = errorJson.optString("detail", "Не удалось скачать файл.");
                    postError(callback, new ApiException(message, status));
                    return;
                }
                long total = 0;
                try (InputStream input = connection.getInputStream();
                     FileOutputStream output = new FileOutputStream(temporary)) {
                    byte[] buffer = new byte[64 * 1024];
                    int count;
                    while ((count = input.read(buffer)) != -1) {
                        total += count;
                        if (total > MAX_ATTACHMENT_BYTES) {
                            throw new IOException("Файл превышает лимит 20 МБ.");
                        }
                        output.write(buffer, 0, count);
                    }
                }
                if (destination.exists() && !destination.delete()) {
                    throw new IOException("Не удалось заменить существующий файл.");
                }
                if (!temporary.renameTo(destination)) {
                    throw new IOException("Не удалось сохранить загруженный файл.");
                }
                postSuccess(callback, destination);
            } catch (Exception error) {
                if (temporary != null && temporary.exists()) temporary.delete();
                postError(callback, new ApiException("Не удалось скачать файл из Krutogram.", -1, error));
            } finally {
                if (connection != null) connection.disconnect();
            }
        });
    }

    private static String guessAttachmentMimeType(String fileName) {
        String lower = fileName.toLowerCase(java.util.Locale.US);
        if (lower.endsWith(".jpg") || lower.endsWith(".jpeg")) return "image/jpeg";
        if (lower.endsWith(".png")) return "image/png";
        if (lower.endsWith(".webp")) return "image/webp";
        if (lower.endsWith(".gif")) return "image/gif";
        if (lower.endsWith(".pdf")) return "application/pdf";
        if (lower.endsWith(".txt")) return "text/plain";
        if (lower.endsWith(".csv")) return "text/csv";
        return "application/octet-stream";
    }

    /** Records that the current account has read the chat. */
    public void markChatRead(String chatId, Callback<JSONObject> callback) {
        if (callback == null) return;
        if (getSessionToken() == null) {
            deliverError(callback, "Нет активной сессии Krutogram.");
            return;
        }
        if (isBlank(chatId) || chatId.length() > 64
                || !chatId.matches("[A-Za-z0-9_-]+")) {
            deliverError(callback, "Некорректный идентификатор чата.");
            return;
        }
        execute("POST", "/chats/" + chatId + "/read", null, callback);
    }

    /** Creates a group with the current account as owner. */
    public void createGroup(String title, org.json.JSONArray memberAccountNumbers,
                            Callback<JSONObject> callback) {
        if (callback == null) return;
        if (getSessionToken() == null) {
            deliverError(callback, "Нет активной сессии Krutogram.");
            return;
        }
        if (isBlank(title) || title.trim().length() > 128) {
            deliverError(callback, "Название группы должно содержать от 1 до 128 символов.");
            return;
        }
        JSONObject body = new JSONObject();
        try {
            body.put("title", title.trim());
            body.put("member_account_numbers",
                    memberAccountNumbers == null ? new org.json.JSONArray() : memberAccountNumbers);
        } catch (JSONException impossible) {
            deliverError(callback, "Не удалось подготовить группу.");
            return;
        }
        execute("POST", "/groups", body, callback);
    }

    /** Adds accounts to a group; the server checks owner/admin permissions. */
    public void addGroupMembers(String chatId, org.json.JSONArray memberAccountNumbers,
                                Callback<JSONObject> callback) {
        if (callback == null) return;
        if (getSessionToken() == null) {
            deliverError(callback, "Нет активной сессии Krutogram.");
            return;
        }
        if (!isValidChatId(chatId) || memberAccountNumbers == null
                || memberAccountNumbers.length() == 0 || memberAccountNumbers.length() > 199) {
            deliverError(callback, "Некорректный список участников или идентификатор группы.");
            return;
        }
        JSONObject body = new JSONObject();
        try {
            body.put("member_account_numbers", memberAccountNumbers);
        } catch (JSONException impossible) {
            deliverError(callback, "Не удалось подготовить список участников.");
            return;
        }
        execute("POST", "/groups/" + chatId + "/members", body, callback);
    }

    /** Lists group members visible to the current account. */
    public void getGroupMembers(String chatId, Callback<JSONObject> callback) {
        if (callback == null) return;
        if (!isValidChatId(chatId)) {
            deliverError(callback, "Некорректный идентификатор группы.");
            return;
        }
        execute("GET", "/groups/" + chatId + "/members", null, callback);
    }

    /** Renames a group; the server checks owner/admin permissions. */
    public void renameGroup(String chatId, String title, Callback<JSONObject> callback) {
        if (callback == null) return;
        if (!isValidChatId(chatId) || isBlank(title) || title.trim().length() > 128) {
            deliverError(callback, "Некорректное название группы или идентификатор.");
            return;
        }
        JSONObject body = new JSONObject();
        try {
            body.put("title", title.trim());
        } catch (JSONException impossible) {
            deliverError(callback, "Не удалось подготовить название группы.");
            return;
        }
        execute("PATCH", "/groups/" + chatId, body, callback);
    }

    /** Removes a member from a group; only an owner/admin can perform this action. */
    public void removeGroupMember(String chatId, String accountNumber,
                                  Callback<JSONObject> callback) {
        if (callback == null) return;
        if (!isValidChatId(chatId) || isBlank(accountNumber)
                || !accountNumber.trim().matches("\\+[1-9][0-9]{10,12}")) {
            deliverError(callback, "Некорректный участник или идентификатор группы.");
            return;
        }
        try {
            String encodedNumber = java.net.URLEncoder.encode(
                    accountNumber.trim(), "UTF-8").replace("+", "%20");
            execute("DELETE", "/groups/" + chatId + "/members/" + encodedNumber,
                    null, callback);
        } catch (java.io.UnsupportedEncodingException impossible) {
            deliverError(callback, "Не удалось подготовить запрос.");
        }
    }

    /** Leaves a group unless the current account is its owner. */
    public void leaveGroup(String chatId, Callback<JSONObject> callback) {
        if (callback == null) return;
        if (!isValidChatId(chatId)) {
            deliverError(callback, "Некорректный идентификатор группы.");
            return;
        }
        execute("POST", "/groups/" + chatId + "/leave", null, callback);
    }

    private static boolean isValidChatId(String chatId) {
        return !isBlank(chatId) && chatId.length() <= 64
                && chatId.matches("[A-Za-z0-9_-]+");
    }

    /** Marks one incoming message as delivered to this device/account. */
    public void markMessageDelivered(String chatId, String messageId,
                                     Callback<JSONObject> callback) {
        if (callback == null) return;
        if (!isValidChatId(chatId) || !isValidChatId(messageId)) {
            deliverError(callback, "Некорректный идентификатор сообщения.");
            return;
        }
        execute("POST", "/chats/" + chatId + "/messages/" + messageId
                + "/delivered", null, callback);
    }

    /** Returns per-recipient delivery and read timestamps for a message. */
    public void getMessageReceipts(String chatId, String messageId,
                                   Callback<JSONObject> callback) {
        if (callback == null) return;
        if (!isValidChatId(chatId) || !isValidChatId(messageId)) {
            deliverError(callback, "Некорректный идентификатор сообщения.");
            return;
        }
        execute("GET", "/chats/" + chatId + "/messages/" + messageId
                + "/receipts", null, callback);
    }

    /** Edits a message authored by the current account. */
    public void editMessage(String chatId, String messageId, String newText,
                            Callback<JSONObject> callback) {
        if (callback == null) return;
        if (!isValidChatId(chatId) || !isValidChatId(messageId)
                || isBlank(newText) || newText.trim().length() > 4096) {
            deliverError(callback, "Некорректное сообщение или идентификатор.");
            return;
        }
        JSONObject body = new JSONObject();
        try {
            body.put("body", newText.trim());
        } catch (JSONException impossible) {
            deliverError(callback, "Не удалось подготовить сообщение.");
            return;
        }
        execute("PATCH", "/chats/" + chatId + "/messages/" + messageId, body, callback);
    }

    /** Deletes a message authored by the current account. */
    public void deleteMessage(String chatId, String messageId, Callback<JSONObject> callback) {
        if (callback == null) return;
        if (!isValidChatId(chatId) || !isValidChatId(messageId)) {
            deliverError(callback, "Некорректный идентификатор сообщения.");
            return;
        }
        execute("DELETE", "/chats/" + chatId + "/messages/" + messageId, null, callback);
    }

    /** Forwards a message to another chat the current account belongs to. */
    public void forwardMessage(String sourceChatId, String messageId, String targetChatId,
                               Callback<JSONObject> callback) {
        if (callback == null) return;
        if (!isValidChatId(sourceChatId) || !isValidChatId(messageId)
                || !isValidChatId(targetChatId)) {
            deliverError(callback, "Некорректный идентификатор чата или сообщения.");
            return;
        }
        JSONObject body = new JSONObject();
        try {
            body.put("target_chat_id", targetChatId);
        } catch (JSONException impossible) {
            deliverError(callback, "Не удалось подготовить пересылку.");
            return;
        }
        execute("POST", "/chats/" + sourceChatId + "/messages/" + messageId + "/forward",
                body, callback);
    }

    /** Adds an emoji reaction to a message. */
    public void addMessageReaction(String chatId, String messageId, String reaction,
                                   Callback<JSONObject> callback) {
        if (callback == null) return;
        if (!isValidChatId(chatId) || !isValidChatId(messageId)
                || isBlank(reaction) || reaction.trim().length() > 16) {
            deliverError(callback, "Некорректная реакция или идентификатор.");
            return;
        }
        JSONObject body = new JSONObject();
        try {
            body.put("reaction", reaction.trim());
        } catch (JSONException impossible) {
            deliverError(callback, "Не удалось подготовить реакцию.");
            return;
        }
        execute("POST", "/chats/" + chatId + "/messages/" + messageId + "/reactions",
                body, callback);
    }

    /** Removes the current account's reaction from a message. */
    public void removeMessageReaction(String chatId, String messageId, String reaction,
                                      Callback<JSONObject> callback) {
        if (callback == null) return;
        if (!isValidChatId(chatId) || !isValidChatId(messageId) || isBlank(reaction)) {
            deliverError(callback, "Некорректная реакция или идентификатор.");
            return;
        }
        try {
            String encoded = java.net.URLEncoder.encode(reaction.trim(), "UTF-8");
            execute("DELETE", "/chats/" + chatId + "/messages/" + messageId
                    + "/reactions/" + encoded, null, callback);
        } catch (java.io.UnsupportedEncodingException impossible) {
            deliverError(callback, "Не удалось подготовить запрос.");
        }
    }

    /** Retrieves aggregated reactions for a message. */
    public void getMessageReactions(String chatId, String messageId,
                                    Callback<JSONObject> callback) {
        if (callback == null) return;
        if (!isValidChatId(chatId) || !isValidChatId(messageId)) {
            deliverError(callback, "Некорректный идентификатор сообщения.");
            return;
        }
        execute("GET", "/chats/" + chatId + "/messages/" + messageId
                + "/reactions", null, callback);
    }

    public interface ChatSocketListener {
        void onEvent(JSONObject event);
        void onClosed();
        void onError(String message);
    }

    /**
     * Opens a live event stream for a chat. The listener receives server event JSON
     * on the main thread. The backend currently authenticates this WebSocket with
     * a short-lived session token in the query string; use HTTPS/WSS in production.
     */
    public void connectChatSocket(String chatId, ChatSocketListener listener) {
        if (listener == null || !isValidChatId(chatId)) {
            if (listener != null) listener.onError("Некорректный идентификатор чата.");
            return;
        }
        String token = getSessionToken();
        if (isBlank(token)) {
            MAIN.post(() -> listener.onError("Сначала войдите в Krutogram."));
            return;
        }
        disconnectChatSocket(chatId);
        String base = getBaseUrl();
        String socketBase = base.startsWith("https://")
                ? "wss://" + base.substring(8)
                : base.startsWith("http://") ? "ws://" + base.substring(7) : base;
        while (socketBase.endsWith("/")) {
            socketBase = socketBase.substring(0, socketBase.length() - 1);
        }
        okhttp3.HttpUrl parsed = okhttp3.HttpUrl.parse(
                socketBase + "/ws/chats/" + chatId);
        if (parsed == null) {
            MAIN.post(() -> listener.onError("Некорректный адрес Krutogram API."));
            return;
        }
        okhttp3.HttpUrl socketUrl = parsed.newBuilder()
                .addQueryParameter("token", token)
                .build();
        Request request = new Request.Builder().url(socketUrl).build();
        WebSocket socket = SOCKET_CLIENT.newWebSocket(request, new WebSocketListener() {
            @Override
            public void onMessage(WebSocket webSocket, String text) {
                try {
                    JSONObject event = new JSONObject(text);
                    MAIN.post(() -> listener.onEvent(event));
                } catch (JSONException error) {
                    MAIN.post(() -> listener.onError("Сервер прислал некорректное событие."));
                }
            }

            @Override
            public void onClosed(WebSocket webSocket, int code, String reason) {
                chatSockets.remove(chatId, webSocket);
                MAIN.post(listener::onClosed);
            }

            @Override
            public void onFailure(WebSocket webSocket, Throwable error, Response response) {
                chatSockets.remove(chatId, webSocket);
                String message = response != null
                        ? "WebSocket отклонён сервером: HTTP " + response.code()
                        : "Потеряно соединение с Krutogram.";
                MAIN.post(() -> listener.onError(message));
            }
        });
        chatSockets.put(chatId, socket);
    }

    /** Closes the live event stream for one chat. */
    public void disconnectChatSocket(String chatId) {
        WebSocket socket = chatSockets.remove(chatId);
        if (socket != null) socket.close(1000, "Chat closed");
    }

    /** Closes all active chat event streams, for example on logout. */
    public void disconnectAllChatSockets() {
        for (Map.Entry<String, WebSocket> entry : chatSockets.entrySet()) {
            WebSocket socket = chatSockets.remove(entry.getKey());
            if (socket != null) socket.close(1000, "Session ended");
        }
    }

    private void executeAccount(String path, JSONObject body, Callback<Account> callback) {
        if (callback == null) return;
        // Public auth requests never send the previous token. Keep the current local
        // session if credentials are rejected; replace it only after successful auth.
        execute("POST", path, body, new Callback<JSONObject>() {
            @Override
            public void onSuccess(JSONObject result) {
                try {
                    if (!result.optBoolean("success", false)) {
                        deliverError(callback, result.optString("message", "Сервер отклонил запрос."));
                        return;
                    }
                    // Validate the complete account payload before replacing an existing session.
                    JSONObject account = result.getJSONObject("account");
                    String accountNumber = account.getString("account_number");
                    if (isBlank(accountNumber)) {
                        deliverError(callback, "Сервер вернул пустой номер аккаунта.");
                        return;
                    }
                    String sessionToken = result.optString("access_token", "");
                    if (sessionToken.isEmpty()) {
                        sessionToken = result.optString("session_token", "");
                    }
                    // The API contract requires a server-issued session token.
                    // Never report an authenticated account when the server omitted it.
                    if (sessionToken.isEmpty()) {
                        deliverError(callback, "Сервер подтвердил вход, но не выдал токен сессии.");
                        return;
                    }
                    // Replace the previous session only after the full response is validated.
                    clearLocalSession();
                    storeSessionToken(sessionToken);
                    callback.onSuccess(new Account(account, true));
                } catch (JSONException error) {
                    deliverError(callback, "Сервер вернул ответ в неизвестном формате.");
                }
            }

            @Override
            public void onError(ApiException error) {
                if (callback != null) callback.onError(error);
            }
        });
    }

    private void execute(String method, String path, JSONObject body,
                         Callback<JSONObject> callback) {
        EXECUTOR.execute(() -> {
            HttpURLConnection connection = null;
            try {
                URL url = new URL(getBaseUrl() + path);
                connection = (HttpURLConnection) url.openConnection();
                connection.setRequestMethod(method);
                // Never follow redirects with an API request: protected calls carry a Bearer token.
                // A redirect could otherwise move the request outside the configured server origin.
                connection.setInstanceFollowRedirects(false);
                connection.setConnectTimeout(CONNECT_TIMEOUT_MS);
                connection.setReadTimeout(READ_TIMEOUT_MS);
                connection.setUseCaches(false);
                connection.setRequestProperty("Accept", "application/json");

                // Do not attach a stored session to public auth or health endpoints.
                boolean publicEndpoint = "/health".equals(path)
                        || "/auth/login".equals(path)
                        || "/auth/register".equals(path);
                String sessionToken = publicEndpoint ? null : getSessionToken();
                if (sessionToken != null && !sessionToken.isEmpty()) {
                    connection.setRequestProperty("Authorization", "Bearer " + sessionToken);
                }

                if (body != null) {
                    connection.setDoOutput(true);
                    connection.setRequestProperty("Content-Type", "application/json; charset=utf-8");
                    byte[] payload = body.toString().getBytes(StandardCharsets.UTF_8);
                    try (OutputStream output = connection.getOutputStream()) {
                        output.write(payload);
                    }
                }

                int status = connection.getResponseCode();
                InputStream stream = status >= 200 && status < 300
                        ? connection.getInputStream() : connection.getErrorStream();
                String responseText = readLimited(stream);
                JSONObject response = responseText.isEmpty()
                        ? new JSONObject() : new JSONObject(responseText);

                if (status < 200 || status >= 300) {
                    // A 401 from a protected endpoint means this stored session is no longer valid.
                    // Public login/registration failures must never clear an existing session.
                    if (status == HttpURLConnection.HTTP_UNAUTHORIZED && !publicEndpoint) {
                        clearLocalSession();
                    }
                    String message = response.optString("detail",
                            response.optString("message", "Ошибка сервера."));
                    postError(callback, new ApiException(message, status));
                } else {
                    postSuccess(callback, response);
                }
            } catch (Exception error) {
                postError(callback, new ApiException(
                        "Не удалось связаться с Krutogram API. Проверь адрес сервера и подключение.",
                        -1, error));
            } finally {
                if (connection != null) connection.disconnect();
            }
        });
    }

    private static String readLimited(InputStream stream) throws IOException {
        if (stream == null) return "";
        try (InputStream input = stream;
             ByteArrayOutputStream output = new ByteArrayOutputStream()) {
            byte[] buffer = new byte[4096];
            int total = 0;
            int count;
            while ((count = input.read(buffer)) != -1) {
                total += count;
                if (total > MAX_RESPONSE_BYTES) {
                    throw new IOException("Ответ сервера слишком большой.");
                }
                output.write(buffer, 0, count);
            }
            return new String(output.toByteArray(), StandardCharsets.UTF_8);
        }
    }

    private static <T> void postSuccess(Callback<T> callback, T value) {
        if (callback == null) return;
        MAIN.post(() -> callback.onSuccess(value));
    }

    private static void postError(Callback<?> callback, ApiException error) {
        if (callback == null) return;
        MAIN.post(() -> callback.onError(error));
    }

    private static void deliverError(Callback<?> callback, String message) {
        postError(callback, new ApiException(message, 0));
    }

    private static boolean isBlank(String value) {
        return value == null || value.trim().isEmpty();
    }
}
