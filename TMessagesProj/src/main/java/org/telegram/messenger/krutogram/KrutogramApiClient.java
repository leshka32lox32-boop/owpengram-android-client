package org.telegram.messenger.krutogram;

import android.content.Context;
import android.content.SharedPreferences;
import android.os.Handler;
import android.os.Looper;

import org.json.JSONException;
import org.json.JSONObject;

import java.io.BufferedReader;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/**
 * Small native HTTP client for the existing Krutogram FastAPI auth API.
 *
 * Current backend contract:
 *   POST /auth/register { kruto_number, code, password }
 *   POST /auth/login    { kruto_number, password }
 *   GET  /health
 *
 * This client intentionally does not store passwords or pretend that the
 * current API issues a durable session token. Session support must be added
 * server-side before authenticated messaging can be integrated.
 */
public final class KrutogramApiClient {
    private static final String PREFS = "krutogram_api";
    private static final String KEY_BASE_URL = "base_url";
    private static final String KEY_SESSION_TOKEN = "session_token";
    private static final String DEFAULT_BASE_URL = "http://127.0.0.1:8000";
    private static final int CONNECT_TIMEOUT_MS = 10000;
    private static final int READ_TIMEOUT_MS = 15000;
    private static final int MAX_RESPONSE_BYTES = 1024 * 1024;

    private static final ExecutorService EXECUTOR = Executors.newSingleThreadExecutor();
    private static final Handler MAIN = new Handler(Looper.getMainLooper());

    private final SharedPreferences preferences;

    public interface Callback<T> {
        void onSuccess(T value);
        void onError(ApiException error);
    }

    public static final class Account {
        public final String krutoNumber;
        public final String displayName;
        public final boolean hasSession;

        private Account(JSONObject json, boolean hasSession) throws JSONException {
            krutoNumber = json.getString("kruto_number");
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
    }

    public String getBaseUrl() {
        return preferences.getString(KEY_BASE_URL, DEFAULT_BASE_URL);
    }

    /** Returns the opaque server-issued token, or null before session support is enabled. */
    public String getSessionToken() {
        return preferences.getString(KEY_SESSION_TOKEN, null);
    }

    /** Clears the local token. Server-side revocation must also be implemented. */
    public void clearLocalSession() {
        preferences.edit().remove(KEY_SESSION_TOKEN).apply();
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

    public void register(String krutoNumber, String code, String password,
                         Callback<Account> callback) {
        if (isBlank(krutoNumber) || isBlank(code) || password == null || password.length() < 8) {
            deliverError(callback, "Проверь KR-номер, код и пароль (минимум 8 символов).");
            return;
        }
        JSONObject body = new JSONObject();
        try {
            body.put("kruto_number", krutoNumber.trim().toUpperCase());
            body.put("code", code.trim());
            body.put("password", password);
        } catch (JSONException impossible) {
            deliverError(callback, "Не удалось подготовить запрос.");
            return;
        }
        executeAccount("/auth/register", body, callback);
    }

    public void login(String krutoNumber, String password, Callback<Account> callback) {
        if (isBlank(krutoNumber) || password == null || password.isEmpty()) {
            deliverError(callback, "Введи KR-номер и пароль.");
            return;
        }
        JSONObject body = new JSONObject();
        try {
            body.put("kruto_number", krutoNumber.trim().toUpperCase());
            body.put("password", password);
        } catch (JSONException impossible) {
            deliverError(callback, "Не удалось подготовить запрос.");
            return;
        }
        executeAccount("/auth/login", body, callback);
    }

    private void executeAccount(String path, JSONObject body, Callback<Account> callback) {
        if (callback == null) return;
        execute("POST", path, body, new Callback<JSONObject>() {
            @Override
            public void onSuccess(JSONObject result) {
                try {
                    if (!result.optBoolean("success", false)) {
                        deliverError(callback, result.optString("message", "Сервер отклонил запрос."));
                        return;
                    }
                    JSONObject account = result.getJSONObject("account");
                    String sessionToken = result.optString("access_token", "");
                    if (sessionToken.isEmpty()) {
                        sessionToken = result.optString("session_token", "");
                    }
                    boolean hasSession = !sessionToken.isEmpty();
                    if (hasSession) {
                        preferences.edit().putString(KEY_SESSION_TOKEN, sessionToken).apply();
                    }
                    callback.onSuccess(new Account(account, hasSession));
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
