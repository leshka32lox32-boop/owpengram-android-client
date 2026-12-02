package org.telegram.ui;

import android.content.Context;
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
import org.telegram.ui.ActionBar.AlertDialog;
import org.telegram.ui.ActionBar.BaseFragment;
import org.telegram.ui.ActionBar.Theme;

import java.util.ArrayList;

/**
 * Initial native test hub for the independent Krutogram REST backend.
 * It deliberately uses the server as the source of truth for balances,
 * gifts, NFT ownership and private chat messages.
 */
public class KrutogramHubActivity extends BaseFragment {
    private KrutogramApiClient api;
    private LinearLayout content;
    private TextView walletText;
    private TextView chatsText;
    private TextView giftsText;
    private TextView nftsText;
    private JSONArray walletTransactions;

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
            @Override
            public void onItemClick(int id) {
                if (id == -1) finishFragment();
            }
        });

        ScrollView scroll = new ScrollView(context);
        scroll.setFillViewport(true);
        content = new LinearLayout(context);
        content.setOrientation(LinearLayout.VERTICAL);
        content.setPadding(AndroidUtilities.dp(16), AndroidUtilities.dp(12),
                AndroidUtilities.dp(16), AndroidUtilities.dp(28));
        scroll.addView(content, new ScrollView.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));

        addSection("Чаты");
        chatsText = addInfo("Загружаем чаты…");
        addButton("Создать личный чат", this::createChat);
        addButton("Создать группу", this::createGroup);
        addButton("Обновить список чатов", this::loadChats);

        addSection("Баланс");
        walletText = addInfo("Загружаем Stars и Gram…");
        addButton("Обновить баланс", this::loadWallet);
        addButton("История операций", this::showWalletHistory);
        addButton("Перевести Stars", () -> startTransfer("STARS"));
        addButton("Перевести Gram", () -> startTransfer("GRAM"));

        addSection("Подарки");
        giftsText = addInfo("Загружаем подарки…");
        addButton("Каталог подарков", this::showGiftCatalogue);
        addButton("История подарков", this::loadGifts);

        addSection("NFT-коллекция");
        nftsText = addInfo("Загружаем коллекцию…");
        addButton("Обновить NFT", this::loadNfts);

        addInfo("Тестовый интерфейс Krutogram. Данные и операции проверяются сервером.");
        fragmentView = scroll;
        reloadAll();
        return fragmentView;
    }

    private void addSection(String title) {
        TextView view = new TextView(getParentActivity());
        view.setText(title);
        view.setTextSize(TypedValue.COMPLEX_UNIT_DIP, 19);
        view.setTypeface(AndroidUtilities.getTypeface("fonts/rmedium.ttf"));
        view.setTextColor(Theme.getColor(Theme.key_windowBackgroundWhiteBlackText));
        view.setPadding(0, AndroidUtilities.dp(18), 0, AndroidUtilities.dp(8));
        content.addView(view, new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));
    }

    private TextView addInfo(String value) {
        TextView view = new TextView(getParentActivity());
        view.setText(value);
        view.setTextSize(TypedValue.COMPLEX_UNIT_DIP, 14);
        view.setTextColor(Theme.getColor(Theme.key_windowBackgroundWhiteGrayText));
        view.setPadding(AndroidUtilities.dp(2), AndroidUtilities.dp(4),
                AndroidUtilities.dp(2), AndroidUtilities.dp(8));
        content.addView(view, new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));
        return view;
    }

    private void addButton(String label, Runnable action) {
        Button button = new Button(getParentActivity());
        button.setText(label);
        button.setAllCaps(false);
        button.setOnClickListener(v -> action.run());
        LinearLayout.LayoutParams params = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, AndroidUtilities.dp(48));
        params.bottomMargin = AndroidUtilities.dp(6);
        content.addView(button, params);
    }

    private void reloadAll() {
        loadWallet();
        loadGifts();
        loadNfts();
        loadChats();
    }

    private void loadWallet() {
        api.getWallet(new KrutogramApiClient.Callback<JSONObject>() {
            @Override
            public void onSuccess(JSONObject result) {
                JSONObject balances = result.optJSONObject("balances");
                walletTransactions = result.optJSONArray("transactions");
                if (walletText != null) {
                    walletText.setText("⭐ Stars: " + (balances == null ? result.optLong("balance") : balances.optLong("STARS"))
                            + "\n◆ Gram: " + (balances == null ? 0 : balances.optLong("GRAM")));
                }
            }
            @Override
            public void onError(KrutogramApiClient.ApiException error) {
                if (walletText != null) walletText.setText("Ошибка баланса: " + error.getMessage());
            }
        });
    }

    private void showWalletHistory() {
        if (walletTransactions == null || walletTransactions.length() == 0) {
            showMessage("История операций", "Операций пока нет.");
            return;
        }
        ArrayList<String> entries = new ArrayList<>();
        for (int i = 0; i < walletTransactions.length(); i++) {
            JSONObject item = walletTransactions.optJSONObject(i);
            if (item == null) continue;
            String currency = item.optString("currency", "STARS");
            long delta = item.optLong("delta");
            entries.add((delta >= 0 ? "+" : "") + delta + " " + currency
                    + " · " + item.optString("reason"));
        }
        new AlertDialog.Builder(getParentActivity())
                .setTitle("История операций")
                .setItems(entries.toArray(new String[0]), null)
                .setPositiveButton("Закрыть", null)
                .show();
    }

    private void startTransfer(String currency) {
        prompt("Перевод " + currency, "Номер аккаунта получателя", recipient ->
                prompt("Сумма " + currency, "Количество", amountText -> {
                    try {
                        long amount = Long.parseLong(amountText.trim());
                        api.transferCurrency(recipient, currency, amount, callback(result -> {
                            showMessage("Готово", "Перевод выполнен.");
                            loadWallet();
                        }));
                    } catch (NumberFormatException e) {
                        showMessage("Ошибка", "Введи целое положительное число.");
                    }
                }));
    }

    private void showGiftCatalogue() {
        api.getGiftCatalog(new KrutogramApiClient.Callback<JSONObject>() {
            @Override
            public void onSuccess(JSONObject result) {
                JSONArray gifts = result.optJSONArray("gifts");
                if (gifts == null || gifts.length() == 0) {
                    showMessage("Подарки", "Каталог пока пуст.");
                    return;
                }
                ArrayList<String> labels = new ArrayList<>();
                ArrayList<String> ids = new ArrayList<>();
                for (int i = 0; i < gifts.length(); i++) {
                    JSONObject gift = gifts.optJSONObject(i);
                    if (gift == null) continue;
                    labels.add(gift.optString("emoji") + " " + gift.optString("name")
                            + " — " + gift.optInt("stars_price") + " Stars · " + gift.optString("rarity"));
                    ids.add(gift.optString("gift_id"));
                }
                new AlertDialog.Builder(getParentActivity())
                        .setTitle("Выбери подарок")
                        .setItems(labels.toArray(new String[0]), (dialog, which) -> {
                            if (which >= 0 && which < ids.size()) {
                                String giftId = ids.get(which);
                                prompt("Отправить подарок", "Номер аккаунта получателя", recipient ->
                                        prompt("Подпись", "Сообщение (необязательно)", message ->
                                                api.createPrivateChat(recipient, callback(chatResult -> {
                                                    JSONObject chat = chatResult.optJSONObject("chat");
                                                    if (chat == null) {
                                                        showMessage("Ошибка", "Сервер не вернул созданный чат.");
                                                        return;
                                                    }
                                                    api.sendGift(chat.optString("id"), giftId, recipient, message, callback(sent -> {
                                                        showMessage("Подарок отправлен", "Подарок доставлен в личный чат, Stars списаны с баланса.");
                                                        loadWallet();
                                                        loadGifts();
                                                        loadNfts();
                                                    }));
                                                }))));
                            }
                        }).show();
            }
            @Override
            public void onError(KrutogramApiClient.ApiException error) {
                showMessage("Ошибка", error.getMessage());
            }
        });
    }

    private void loadGifts() {
        api.getGiftHistory(new KrutogramApiClient.Callback<JSONObject>() {
            @Override
            public void onSuccess(JSONObject result) {
                JSONArray gifts = result.optJSONArray("gifts");
                int count = gifts == null ? 0 : gifts.length();
                if (giftsText != null) {
                    giftsText.setText("Отправлено и получено подарков: " + count);
                    if (count > 0) {
                        ArrayList<String> labels = new ArrayList<>();
                        for (int i = 0; i < gifts.length(); i++) {
                            JSONObject gift = gifts.optJSONObject(i);
                            if (gift == null) continue;
                            String direction = gift.optBoolean("owned_by_me") ? "Получен" : "Отправлен";
                            labels.add(gift.optString("emoji") + " " + gift.optString("name")
                                    + " · " + direction + " · " + gift.optString("rarity"));
                        }
                        giftsText.setOnClickListener(v -> new AlertDialog.Builder(getParentActivity())
                                .setTitle("История подарков")
                                .setItems(labels.toArray(new String[0]), null)
                                .setPositiveButton("Закрыть", null)
                                .show());
                    } else {
                        giftsText.setOnClickListener(null);
                    }
                }
            }
            @Override
            public void onError(KrutogramApiClient.ApiException error) {
                if (giftsText != null) giftsText.setText("Ошибка подарков: " + error.getMessage());
            }
        });
    }

    private void loadNfts() {
        api.getCollectibles(new KrutogramApiClient.Callback<JSONObject>() {
            @Override
            public void onSuccess(JSONObject result) {
                JSONArray nfts = result.optJSONArray("collectibles");
                int count = nfts == null ? 0 : nfts.length();
                if (nftsText != null) nftsText.setText("NFT в коллекции: " + count);
                if (count > 0) {
                    ArrayList<String> labels = new ArrayList<>();
                    ArrayList<String> ids = new ArrayList<>();
                    for (int i = 0; i < nfts.length(); i++) {
                        JSONObject nft = nfts.optJSONObject(i);
                        if (nft == null) continue;
                        labels.add(nft.optString("emoji") + " " + nft.optString("name") + " · " + nft.optString("rarity"));
                        ids.add(nft.optString("instance_id"));
                    }
                    if (nftsText != null) nftsText.setOnClickListener(v ->
                            new AlertDialog.Builder(getParentActivity()).setTitle("Передать NFT")
                                    .setItems(labels.toArray(new String[0]), (d, which) -> {
                                        if (which >= 0 && which < ids.size()) {
                                            prompt("Передача NFT", "Номер аккаунта получателя", recipient ->
                                                    api.transferCollectible(ids.get(which), recipient, callback(moved -> {
                                                        showMessage("NFT передан", "Право владения обновлено на сервере.");
                                                        loadNfts();
                                                    })));
                                        }
                                    }).show());
                } else if (nftsText != null) {
                    nftsText.setOnClickListener(null);
                }
            }
            @Override
            public void onError(KrutogramApiClient.ApiException error) {
                if (nftsText != null) nftsText.setText("Ошибка NFT: " + error.getMessage());
            }
        });
    }

    private void loadChats() {
        api.getChats(new KrutogramApiClient.Callback<JSONObject>() {
            @Override
            public void onSuccess(JSONObject result) {
                JSONArray chats = result.optJSONArray("chats");
                int count = chats == null ? 0 : chats.length();
                if (chatsText != null) chatsText.setText("Чатов: " + count);
                if (count > 0) {
                    ArrayList<String> labels = new ArrayList<>();
                    ArrayList<String> ids = new ArrayList<>();
                    for (int i = 0; i < chats.length(); i++) {
                        JSONObject chat = chats.optJSONObject(i);
                        if (chat == null) continue;
                        String title = chat.optString("title");
                        if (title.isEmpty()) title = "Личный чат";
                        String preview = chat.optString("last_message");
                        labels.add(title + (preview.isEmpty() ? "" : "\n" + preview));
                        ids.add(chat.optString("id"));
                    }
                    if (chatsText != null) chatsText.setOnClickListener(v ->
                            new AlertDialog.Builder(getParentActivity()).setTitle("Открыть чат")
                                    .setItems(labels.toArray(new String[0]), (d, which) -> {
                                        if (which >= 0 && which < ids.size()) openChat(ids.get(which));
                                    }).show());
                } else if (chatsText != null) {
                    chatsText.setOnClickListener(null);
                }
            }
            @Override
            public void onError(KrutogramApiClient.ApiException error) {
                if (chatsText != null) chatsText.setText("Ошибка чатов: " + error.getMessage());
            }
        });
    }

    private void createGroup() {
        prompt("Новая группа", "Название группы", title -> {
            if (title.isEmpty()) {
                showMessage("Группа", "Укажи название группы.");
                return;
            }
            prompt("Участники", "Номера через запятую (+12345678901)", numbers -> {
                JSONArray members = new JSONArray();
                for (String value : numbers.split(",")) {
                    String number = value.trim();
                    if (!number.isEmpty()) members.put(number);
                }
                api.createGroup(title, members, callback(result -> {
                    showMessage("Группа создана", "Группа «" + title + "» создана.");
                    loadChats();
                }));
            });
        });
    }

    private void createChat() {
        prompt("Новый чат", "Номер аккаунта собеседника", number ->
                api.createPrivateChat(number, callback(result -> {
                    JSONObject chat = result.optJSONObject("chat");
                    if (chat != null) openChat(chat.optString("id"));
                    loadChats();
                })));
    }

    private void openChat(String chatId) {
        if (chatId == null || chatId.trim().isEmpty()) {
            showMessage("Чат", "Сервер не вернул идентификатор чата.");
            return;
        }
        presentFragment(new KrutogramChatActivity(chatId));
    }

    private <T> KrutogramApiClient.Callback<T> callback(java.util.function.Consumer<T> success) {
        return new KrutogramApiClient.Callback<T>() {
            @Override
            public void onSuccess(T result) {
                success.accept(result);
            }
            @Override
            public void onError(KrutogramApiClient.ApiException error) {
                showMessage("Ошибка Krutogram", error.getMessage());
            }
        };
    }

    private interface InputCallback {
        void onValue(String value);
    }

    private void prompt(String title, String hint, InputCallback callback) {
        EditText input = new EditText(getParentActivity());
        input.setSingleLine(true);
        input.setHint(hint);
        input.setInputType(InputType.TYPE_CLASS_TEXT);
        new AlertDialog.Builder(getParentActivity())
                .setTitle(title)
                .setView(input)
                .setNegativeButton("Отмена", null)
                .setPositiveButton("Продолжить", (dialog, which) ->
                        callback.onValue(input.getText().toString().trim()))
                .show();
    }

    private void showMessage(String title, String message) {
        if (getParentActivity() == null) return;
        new AlertDialog.Builder(getParentActivity())
                .setTitle(title)
                .setMessage(message)
                .setPositiveButton("ОК", null)
                .show();
    }
}
