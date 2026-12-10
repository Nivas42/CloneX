<div align="center">

# CloneX

**A Telegram bot for cloning, copying, and forwarding messages between channels and groups.**

[![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![Pyrogram](https://img.shields.io/badge/Pyrogram-Framework-2CA5E0?logo=telegram&logoColor=white)](https://docs.pyrogram.org/)
[![Docker](https://img.shields.io/badge/Docker-Supported-2496ED?logo=docker&logoColor=white)](https://www.docker.com/)
[![License](https://img.shields.io/badge/License-See%20LICENSE-green)](LICENSE)

[Features](#-features) · [Quick Start](#-quick-start) · [Configuration](#-configuration) · [Docker](#-docker-deployment) · [Troubleshooting](#-troubleshooting) · [Support](#-support)

</div>

---

## 📖 Overview

CloneX makes it easy to migrate content, synchronize channels, and manage multiple Telegram communities. It can copy both **existing** and **newly posted** messages from a source chat to one or more destinations, using either a bot or an optional user session.

## ✨ Features

| Feature | Description |
|---|---|
| **Message Cloning** | Copy messages from source channels or groups to destinations. |
| **Old Message Cloning** | Clone previously published messages from a source chat. |
| **Live Forwarding** | Automatically forward or copy newly received messages. |
| **Multi-Chat Support** | Manage multiple source and destination chats. |
| **Database Storage** | Persist channel and forwarding information via built-in SQL modules. |
| **Bot + User Session** | Use a bot token, or add a user session to reach chats the bot cannot access. |
| **Plugin System** | Extend functionality through modular plugins. |
| **Admin Management** | Restrict operations to the owner and authorized administrators. |
| **Docker Ready** | Deploy in a container with a single command. |

## 🛠️ Tech Stack

- **Language:** Python
- **Telegram Framework:** Pyrogram
- **Database:** SQL (integrated modules)
- **Deployment:** Docker

## 📋 Prerequisites

- Python 3.10 or later
- Git
- A Telegram account
- A Telegram bot token
- Telegram API ID and API Hash
- Docker *(optional)*

## 🔑 Getting Your Credentials

<details>
<summary><b>1. Bot token</b></summary>

1. Open [@BotFather](https://t.me/BotFather) on Telegram.
2. Send `/newbot` and follow the prompts.
3. Copy the generated bot token.

</details>

<details>
<summary><b>2. API ID and API Hash</b></summary>

1. Visit [my.telegram.org/apps](https://my.telegram.org/apps) and log in.
2. Open **API Development Tools** and create an application if prompted.
3. Copy your `APP_ID` and `API_HASH`.

</details>

<details>
<summary><b>3. Your Telegram user ID</b></summary>

1. Start [@userinfobot](https://t.me/userinfobot).
2. Copy the numerical ID it returns.

</details>

## ⚙️ Configuration

### Environment Variables

| Variable | Required | Description |
|---|:---:|---|
| `BOT_TOKEN` | ✅ | Bot token from @BotFather. |
| `APP_ID` | ✅ | API application ID from my.telegram.org. |
| `API_HASH` | ✅ | API application hash from my.telegram.org. |
| `OWNER_ID` | ✅ | Telegram user ID of the bot owner. |
| `ADMINS` | ❌ | Additional admin user IDs, separated by spaces. |
| `SESSION` | ❌ | Pyrogram session string, for accessing source chats the bot cannot. |

### Example `.env`

```env
BOT_TOKEN=YOUR_BOT_TOKEN
APP_ID=YOUR_APP_ID
API_HASH=YOUR_API_HASH
OWNER_ID=YOUR_TELEGRAM_USER_ID

# Optional
ADMINS=123456789 987654321
SESSION=
```

> **🔒 Security:** Never commit your bot token, API hash, or session string. Keep them in private environment variables or an untracked `.env` file.

## 🚀 Quick Start

**1. Clone the repository**

```bash
git clone https://github.com/Nivas42/CloneX.git
cd CloneX
```

Alternatively, use **Code → Download ZIP** on the [GitHub repository](https://github.com/Nivas42/CloneX) and extract it.

**2. Create a virtual environment** *(recommended)*

```bash
python -m venv venv
```

```bash
# Linux / macOS
source venv/bin/activate

# Windows (PowerShell)
venv\Scripts\activate
```

**3. Install dependencies**

```bash
pip install -r requirements.txt
```

**4. Run the bot**

```bash
python main.py
```

You can also run it as a package:

```bash
python -m clonebot
```

Check the terminal logs to confirm the bot has connected successfully.

## 🐳 Docker Deployment

**Build the image**

```bash
docker build -t clonex:latest .
```

**Run the container**

```bash
docker run -d \
  --name clonex \
  --restart unless-stopped \
  --env-file .env \
  clonex:latest
```

**Manage the container**

| Action | Command |
|---|---|
| View logs | `docker logs -f clonex` |
| Stop | `docker stop clonex` |
| Restart | `docker restart clonex` |
| Remove | `docker rm -f clonex` |

## 🤖 Bot Setup

1. Start your bot on Telegram with `/start`.
2. Ensure the bot (or the configured user session) can access the source chats.
3. Add the bot to your destination channel or group.
4. Grant it permission to post messages.
5. Send `/help` to see the available commands.

### Commands

| Command | Description |
|---|---|
| `/start` | Start the bot and show the welcome message. |
| `/help` | List available commands and usage. |

> Command availability depends on the loaded plugins. Use `/help` for the complete, accurate list.

## 🔐 Permissions & Access

- The bot must be able to access the source chats.
- The bot needs permission to post in destination chats.
- For private sources, add the bot or an authorized user account to the chat.
- If bot access isn't possible, configure a user `SESSION`.
- Only the owner and authorized admins should manage the bot.

## 🛠️ Troubleshooting

<details>
<summary><b>Bot not starting</b></summary>

- Confirm all required environment variables are set.
- Verify dependencies are installed.
- Check that the bot token is valid.
- Review the terminal logs for Python exceptions.

</details>

<details>
<summary><b>Bot not receiving messages</b></summary>

- Verify the bot or user session has access to the source chat.
- Check the bot's group privacy settings.
- Confirm the required Telegram permissions.

</details>

<details>
<summary><b>Zero indexed messages</b></summary>

- Confirm the source chat is accessible.
- Verify the indexing operation was started correctly.
- Check the bot or session permissions.
- Look for database or Telegram API errors in the logs.

</details>

<details>
<summary><b>Zero forwarded messages</b></summary>

- Confirm source and destination chats are configured correctly.
- Verify the bot can send messages to the destination.
- Check that the source messages are accessible.
- Review the forwarding plugin logs.

</details>

<details>
<summary><b>Docker container stops</b></summary>

```bash
docker ps -a
docker logs -f clonex
```

Fix any configuration errors reported, then restart the container.

</details>

## 📁 Project Structure

```text
CloneX/
├── clonebot/
│   ├── db/
│   │   ├── clone_sql.py        # indexed files + clone channel plan
│   │   └── forward_sql.py      # live-forward chat pairs
│   ├── plugins/
│   │   ├── chats.py            # chat pair manager (/chats)
│   │   ├── clone.py            # clone engine, /clone /status /reclone
│   │   ├── commands.py         # menu, settings, tools, prompts
│   │   ├── forward.py          # live forwarding + statistics
│   │   └── index.py            # channel indexing
│   ├── utils/
│   │   ├── constants.py
│   │   ├── control.py          # NEW: task state, pause/stop, speed profiles
│   │   ├── file_support.py
│   │   ├── store.py            # NEW: permanent settings (default destination)
│   │   ├── ui.py               # NEW: cards, buttons, panels, prompts
│   │   └── util_support.py
│   ├── __init__.py
│   └── __main__.py
├── .dockerignore
├── .gitignore
├── Dockerfile
├── LICENSE
├── README.md
├── requirements.txt
├── runtime.txt
└── main.py
```

## 💬 Support

- 📢 **Updates:** [EL Updates](https://t.me/ELUpdates)
- 🛟 **Support Group:** [EL Support](https://t.me/ELSupport)

For bug reports or feature requests, please reach out through the support group.

## ⚖️ Disclaimer

CloneX is intended for legitimate content management, backup, and migration. Use it only with proper authorization to access and copy content, and respect Telegram's Terms of Service, copyright law, and the privacy of others. The author is not responsible for misuse of this software.

## 📄 License

Distributed under the license included in the repository. See [LICENSE](LICENSE) for details.

---

<div align="center">

**Developed and maintained by Nivas**

⭐ If CloneX is useful to you, consider starring the repository.

</div>
