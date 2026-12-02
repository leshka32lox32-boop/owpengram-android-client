package org.telegram.ui;

import android.content.Context;
import android.graphics.Typeface;
import android.text.InputType;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;

import org.json.JSONArray;
import org.json.JSONObject;
import org.telegram.messenger.AndroidUtilities;
import org.telegram.messenger.krutogram.KrutogramApiClient;
import org.telegram.ui.ActionBar.ActionBar;
import org.telegram.ui.ActionBar.BaseFragment;
import org.telegram.ui.ActionBar.Theme;

/** Native REST/WebSocket conversation screen for Krutogram. */
public class KrutogramChatActivity extends BaseFragment {
    private final String chatId;
    private KrutogramApiClient api;
    private LinearLayout messages;
    private ScrollView scroll;
    private EditText composer;
    private TextView status;
    private boolean socketConnected;

    public KrutogramChatActivity(String chatId) {
        this.chatId = chatId;
    }

    @Override
    public boolean onFragmentCreate() {
        api = new KrutogramApiClient(getParentActivity());
        return super.onFragmentCreate();
    }

    @Override
    public View createView(Context context) {
        super.createView(context);
        actionBar.setBackButtonImage(org.telegram.messenger.R.drawable.ic_ab_back);
        actionBar.setTitle("Krutogram");
        actionBar.setActionBarMenuOnItemClick(new ActionBar.ActionBarMenuOnItemClick() {
            @Override public void onItemClick(int id) {
                if (id == -1) finishFragment();
            }
        });

        LinearLayout root = new LinearLayout(context);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setBackgroundColor(Theme.getColor(Theme.key_windowBackgroundGray));

        status = new TextView(context);
        status.setText("Подключаемся к Krutogram…");
        status.setTextSize(TypedValue.COMPLEX_UNIT_DIP, 12);
        status.setTextColor(Theme.getColor(Theme.key_windowBackgroundWhiteGrayText));
        status.setPadding(AndroidUtilities.dp(12), AndroidUtilities.dp(6),
                AndroidUtilities.dp(12), AndroidUtilities.dp(6));
        root.addView(status, new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));

        scroll = new ScrollView(context);
        scroll.setFillViewport(true);
        messages = new LinearLayout(context);
        messages.setOrientation(LinearLayout.VERTICAL);
        messages.setPadding(AndroidUtilities.dp(12), AndroidUtilities.dp(8),
                AndroidUtilities.dp(12), AndroidUtilities.dp(12));
        scroll.addView(messages, new ScrollView.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));
        root.addView(scroll, new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f));

        LinearLayout composerRow = new LinearLayout(context);
        composerRow.setGravity(Gravity.CENTER_VERTICAL);
        composerRow.setPadding(AndroidUtilities.dp(8), AndroidUtilities.dp(6),
                AndroidUtilities.dp(8), AndroidUtilities.dp(6));
        composerRow.setBackgroundColor(Theme.getColor(Theme.key_windowBackgroundWhite));
        composer = new EditText(context);
        composer.setSingleLine(false);
        composer.setMaxLines(4);
        composer.setHint("Сообщение");
        composer.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_FLAG_CAP_SENTENCES
                | InputType.TYPE_TEXT_FLAG_MULTI_LINE);
        composerRow.addView(composer, new LinearLayout.LayoutParams(0,
                ViewGroup.LayoutParams.WRAP_CONTENT, 1f));
        Button send = new Button(context);
        send.setText("Отправить");
        send.setAllCaps(false);
        send.setOnClickListener(v -> sendMessage());
        composerRow.addView(send, new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, AndroidUtilities.dp(48)));
        root.addView(composerRow);
        fragmentView = root;
        loadMessages();
        connectSocket();
        return fragmentView;
    }

    private void loadMessages() {
        api.getMessages(chatId, 100, null, new KrutogramApiClient.Callback<JSONObject>() {
            @Override public void onSuccess(JSONObject result) {
                if (messages == null || getParentActivity() == null) return;
                messages.removeAllViews();
                JSONArray items = result.optJSONArray("messages");
                if (items == null || items.length() == 0) {
                    addMessageBubble("Пока нет сообщений", false);
                } else {
                    for (int i = 0; i < items.length(); i++) {
                        JSONObject item = items.optJSONObject(i);
                        if (item == null) continue;
                        String body = item.optString("body", "");
                        JSONObject attachment = item.optJSONObject("attachment");
                        if (attachment != null) body += "\n📎 " + attachment.optString("name", "Вложение");
                        JSONObject gift = item.optJSONObject("gift");
                        if (gift != null) body += "\n" + gift.optString("emoji", "🎁") + " " + gift.optString("name", "Подарок");
                        addMessageBubble(body, true);
                    }
                }
                status.setText(socketConnected ? "● В сети" : "История загружена · подключаем обновления");
                scroll.post(() -> scroll.fullScroll(View.FOCUS_DOWN));
                api.markChatRead(chatId, new KrutogramApiClient.Callback<JSONObject>() {
                    @Override public void onSuccess(JSONObject ignored) { }
                    @Override public void onError(KrutogramApiClient.ApiException error) { }
                });
            }
            @Override public void onError(KrutogramApiClient.ApiException error) {
                if (status != null) status.setText("Ошибка загрузки: " + error.getMessage());
            }
        });
    }

    private void addMessageBubble(String body, boolean bubble) {
        TextView item = new TextView(getParentActivity());
        item.setText(body);
        item.setTextSize(TypedValue.COMPLEX_UNIT_DIP, 15);
        item.setTextColor(Theme.getColor(Theme.key_windowBackgroundWhiteBlackText));
        item.setPadding(AndroidUtilities.dp(12), AndroidUtilities.dp(9),
                AndroidUtilities.dp(12), AndroidUtilities.dp(9));
        item.setBackgroundColor(Theme.getColor(Theme.key_windowBackgroundWhite));
        LinearLayout.LayoutParams params = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        params.bottomMargin = AndroidUtilities.dp(6);
        messages.addView(item, params);
    }

    private void sendMessage() {
        String body = composer.getText().toString().trim();
        if (body.isEmpty()) return;
        composer.setEnabled(false);
        api.sendMessage(chatId, body, new KrutogramApiClient.Callback<JSONObject>() {
            @Override public void onSuccess(JSONObject result) {
                if (composer == null) return;
                composer.setText("");
                composer.setEnabled(true);
                loadMessages();
            }
            @Override public void onError(KrutogramApiClient.ApiException error) {
                if (composer == null) return;
                composer.setEnabled(true);
                status.setText("Не отправлено: " + error.getMessage());
            }
        });
    }

    private void connectSocket() {
        api.connectChatSocket(chatId, new KrutogramApiClient.ChatSocketListener() {
            @Override public void onEvent(JSONObject event) {
                if (getParentActivity() == null) return;
                String type = event.optString("type");
                if ("connected".equals(type)) {
                    socketConnected = true;
                    status.setText("● В сети");
                } else if ("message.new".equals(type) || "message.edited".equals(type)
                        || "message.deleted".equals(type) || "chat.read".equals(type)) {
                    loadMessages();
                }
            }
            @Override public void onClosed() {
                socketConnected = false;
                if (status != null) status.setText("Соединение обновлений закрыто");
            }
            @Override public void onError(String message) {
                socketConnected = false;
                if (status != null) status.setText("История доступна · live: " + message);
            }
        });
    }

    @Override
    public void onFragmentDestroy() {
        if (api != null) api.disconnectChatSocket(chatId);
        messages = null;
        scroll = null;
        composer = null;
        status = null;
        super.onFragmentDestroy();
    }
}
