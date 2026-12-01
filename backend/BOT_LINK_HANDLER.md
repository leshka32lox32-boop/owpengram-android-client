# Telegram bot /link message migration

The bot must stop displaying the old KR identifier. Keep the existing one-time code issuance (auth_link.issue_code(user.id)) and replace the reply text with:

    await message.answer(
        "🔐 ПРИВЯЗКА КРУТОГРАМА\n\n"
        f"Код подтверждения: <code>{code}</code>\n\n"
        "Открой приложение Krutogram, выбери код страны и введи этот код. "
        "Приложение выдаст уникальный номер аккаунта.\n"
        "Код действует 5 минут и используется один раз.",
        parse_mode="HTML"
    )

Do not print kruto_number, ask the user to enter a KR number, or send this code to anyone else.
