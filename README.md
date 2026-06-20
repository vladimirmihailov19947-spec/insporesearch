# InspoResearch — AI анализ YouTube + Telegram комментариев

Инструмент анализирует тысячи комментариев с YouTube и Telegram и выдаёт темы, боли и идеи для контента — на основе реальных данных аудитории.

## Что делает

- Читает комментарии с YouTube по твоей нише
- Читает посты и комментарии из Telegram каналов
- Анализирует через Claude AI
- Выдаёт темы, хуки, цитаты аудитории

## Что нужно

1. **YouTube Data API v3** — бесплатно, [console.cloud.google.com](https://console.cloud.google.com)
2. **Anthropic API** (Claude) — [console.anthropic.com](https://console.anthropic.com), есть стартовый баланс
3. **Telegram API** — [my.telegram.org](https://my.telegram.org), бесплатно
4. Python 3.10+

## Установка

```bash
git clone https://github.com/vladimirmihailov19947-spec/insporesearch
cd insporesearch
pip install -r requirements.txt
```

Создай файл `.env` (скопируй из `.env.example`):

```bash
cp .env.example .env
```

Заполни ключи в `.env`:

```
YOUTUBE_API_KEY=твой_ключ
ANTHROPIC_API_KEY=твой_ключ
TG_API_ID=твой_id
TG_API_HASH=твой_hash
SECRET_KEY=любая_случайная_строка
```

## Запуск

```bash
python app.py
```

Открой браузер: [http://localhost:5055/app](http://localhost:5055/app)

## Telegram сессия

При первом запуске попросит авторизоваться в Telegram — введи номер телефона и код. Сессия сохранится в `tg_session.session`.
