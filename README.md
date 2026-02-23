# YouTube Transcription Telegram Bot

Send a YouTube video URL to the bot and get the full transcript back.

## Setup

### 1. Create a Telegram Bot

1. Open Telegram and message [@BotFather](https://t.me/BotFather)
2. Send `/newbot`, follow the prompts, and copy the **API token**

### 2. Configure

```bash
cp .env.example .env
# Edit .env and paste your token
```

### 3. Install & Run

```bash
pip install -r requirements.txt
python bot.py
```

## Usage

- `/start` — shows a welcome message
- Send any YouTube URL — the bot replies with the full transcript

Supports `youtube.com/watch?v=`, `youtu.be/`, and `youtube.com/shorts/` links.
