<div align="center">
  <img src="assets/logo.svg" alt="Telegram Bot Hosting: a friendly robot in blue and purple" width="840">

# Telegram Bot Hosting

**Your Python bots deserve a place to call home.**

Upload. Get approved. Launch. All from Telegram.

[Getting started](#-quick-start) · [How it works](#-how-it-works) · [Admin panel](#-admin-panel) · [Deployment](#-deployment-options) · [FAQ](#-faq)

> “I was the book and you were the worst chapter of it.”

</div>

---

## ✨ The idea

Telegram Bot Hosting is a button-powered Telegram control panel for running **Python** bots on a Docker host. Users send their files as Telegram documents; the admin reviews **every file** before it becomes available. An approved Python file can then be selected as the entry point for a dedicated container.

### What you get

- 📩 **Approval-first uploads** — the admin receives each file with Approve and Reject buttons.
- 🐍 **Python-only execution** — choose any approved `.py` file as your entry point.
- 📦 **Simple dependencies** — approved `.txt` files are treated as pip requirements lists and installed when the container starts.
- 🧭 **Inline controls** — upload files as documents; run, stop, view logs, and manage everything else with buttons.
- 🛡️ **Admin tools** — approve/reject, ban/unban, change plans, stop bots, and delete user files.
- 🐳 **One Docker container per user** — resource limits and read-only project files are applied.
- 💾 **Persistent records** — users, approvals, and files are stored in your data directory.

## 🗺 How it works

```text
User sends .py / .txt  →  Admin receives file  →  Approve or reject
                                                     ↓ approve
User chooses a .py  →  Docker installs approved .txt dependencies  →  Python starts
```

Every upload, including updates to an existing filename, needs a new approval. Approval of a new file stops that user's current container so they can restart with the new files. Any approved `.txt` file is interpreted as a pip requirements file; use `requirements.txt` if you only need one. `.txt` files are not general-purpose data files here.

Files are kept in one flat directory per user. Python modules in that directory can import one another. Packages requiring native system libraries, special OS packages, a different Python version, or a writable project directory may need a custom runner image or code changes. The default is `python:3.12-slim`. A Python file can be selected as an entry point, but successful execution depends on its code and dependencies.

## 💎 Plans

| Plan | Approved + pending file slots | Max per file | Running containers |
|:--|--:|--:|--:|
| Free | 3 | 2 MB | 1 |
| Pro | 10 | 2 MB | 1 |
| Max | 25 | 2 MB | 1 |

The admin changes plans manually; there is no payment integration. If a plan is downgraded below the existing file count, the files remain, but new uploads are blocked until enough slots are available. Rejected/deleted/replaced files do not count. Pending uploads count until reviewed. Uploaded `.py` and `.txt` files must have simple ASCII filenames, e.g. `main.py` and `requirements.txt`.

## 🚀 Quick start

### 1. What you need

- A Linux machine or VPS with Docker Engine and Docker Compose installed, plus outbound internet access.
- A Telegram bot token from [@BotFather](https://t.me/BotFather).
- Your numeric Telegram user ID. You can use a Telegram ID bot to find it; the admin must also start a private chat with your bot before approval notifications can be delivered.
- A Git installation to clone the repository. Substitute your actual GitHub URL below if it differs.

### 2. Set up the project

```bash
git clone https://github.com/ChocolateGodex/Hosting-bot.git
cd Hosting-bot
mkdir -p data
cp .env.example .env
nano .env
```

Set your own values (no quotes needed):

```dotenv
BOT_TOKEN=your_botfather_token
ADMIN_ID=123456789
HOST_DATA_DIR=/absolute/path/to/Hosting-bot/data
RUNNER_IMAGE=python:3.12-slim
```

`HOST_DATA_DIR` must be the **absolute path on the Docker host**, not a path inside the bot container. To print it, run `pwd` inside the project's `data` directory. Compose uses this same directory for the control bot and user containers. Keep `.env` private:

```bash
chmod 600 .env
docker compose up -d --build
docker compose logs -f hosting-bot
```

Open your bot in Telegram and press **Start** in a private chat, especially on the admin account. The runner image is pulled on first use; the initial start may take longer.

### 3. Deploy your first bot

1. Send `main.py` to the hosting bot **as a document**. Send `requirements.txt` the same way if needed.
2. The admin opens each request, checks the file, and taps **Approve**. The pending list in the admin panel is also available.
3. Tap **🚀 Run a bot** and select `main.py`.
4. Tap **📋 Logs** to see installation output, errors, and the container's current status.
5. To update a file, upload it again and wait for approval; then start the bot again.

For a minimal dependency file, put one package per line, for example:

```text
python-telegram-bot==21.11.1
```

Your hosted bot is a separate program: supply its own token and settings in a way your code understands. This project does not have a per-user secrets manager. Avoid putting credentials in files shared with other people or publishing them to GitHub; the administrator can review uploaded files and access the host.

## 🛡 Admin panel

Only the Telegram account whose numeric ID matches `ADMIN_ID` can access admin callbacks. Open **🛡 Admin panel** from the home menu.

| Control | What it does |
|:--|:--|
| Pending approvals | View the uploaded file and approve or reject it. |
| Users | Browse registered users and inspect a user. |
| Change plan | Set Free, Pro, or Max manually. |
| Ban / unban | Block or restore access; banning also stops the user's container. |
| Manage files | Delete an approved or pending file. |
| Stop bot | Stop and remove a user's container. |

Deleting an approved file stops that user's container. Only one admin ID is supported. Users are registered when they interact with the bot. Pending uploads remain available in the admin panel if the original notification could not be delivered.

## 🌍 Deployment options

The control bot needs access to a **Docker Engine on the same host** and a shared host directory for uploaded files. A normal managed web service generally does not expose a Docker socket or let containers launch sibling containers. The included `railway.json` and `render.yaml` describe the control-bot build only; they do **not** provide a Docker daemon or shared host filesystem. Standard Railway and Render services therefore cannot run this project as a complete hosting platform without a separately engineered worker architecture.

The straightforward choice is a Linux VM/VPS with a private Docker host:

| Platform | Suggested route |
|:--|:--|
| Any Docker VPS | Install Docker Engine and Compose, then follow Quick start. |
| AWS | Launch an EC2 Linux instance, install Docker and Compose, then follow Quick start. |
| Google Cloud | Create a Compute Engine Linux VM, install Docker and Compose, then follow Quick start. |
| Microsoft Azure | Create a Linux Virtual Machine, install Docker and Compose, then follow Quick start. |
| DigitalOcean | Create a Linux Droplet, install Docker and Compose, then follow Quick start. |
| Oracle Cloud | Create a Linux Compute instance, install Docker and Compose, then follow Quick start. |
| Railway | `railway.json` is included for the control bot; use a suitable self-managed worker redesign for actual hosting. |
| Render | `render.yaml` is included for the control bot; use a suitable self-managed worker redesign for actual hosting. |

For any VM, ensure the hosting bot can reach Telegram, Docker can pull the runner image, and running user bots can reach the services they require. No public inbound HTTP port is needed for Telegram long polling. Back up the `data` directory securely and keep `.env` separately.

## ⚙️ Configuration

| Environment variable | Required | Purpose |
|:--|:--|:--|
| `BOT_TOKEN` | Yes | Token for the hosting Telegram bot. |
| `ADMIN_ID` | Yes | Numeric Telegram ID of the single administrator. |
| `HOST_DATA_DIR` | Yes for Compose | Absolute directory on the Docker host, shared with the control bot. |
| `RUNNER_IMAGE` | No | Runner image; defaults to `python:3.12-slim`. |
| `DATA_DIR` | No | Path to data from inside the controller; Compose sets `/data`. |

The container name is `tbh-user-<telegram-id>`. Containers are stopped and removed when a user stops a bot, is banned, or has an approved file changed or removed. User containers do not automatically restart after a host reboot. Dependency installation happens on each start, and its output is visible in Logs. Running processes can write temporary files under `/tmp`; changes there do not persist. Project files are mounted read-only.

## 🔐 Operating advice

Review code and dependency lists before approval. Docker isolation reduces risk but **does not make arbitrary code safe**: hosted programs have network access, may reach private services or cloud metadata, and can consume resources or expose secrets. The controller has access to the Docker socket, which grants powerful control over the host. Use a dedicated, isolated machine, restrict network egress and access to internal/metadata endpoints at the infrastructure level, keep Docker updated, and host only people you trust unless you add stronger isolation and abuse controls. Avoid exposing the Docker API or socket to the internet. Use backups, monitor disk usage, and keep tokens in environment variables rather than Git.

## 🧩 FAQ

**Why does a file say pending?** The administrator must approve every upload before it can be run or installed. Admins can reopen the request from Pending approvals.

**Why did my bot stop after an approval?** Approved file changes stop the current container so its next start uses the updated project. Press Run a bot to start it again.

**Why is my bot not running after I tap Start?** Container creation can succeed even if pip or your script then fails. Open Logs for the actual status and output. Check dependency compatibility and your bot's configuration.

**Can I host Node.js, PHP, or arbitrary Docker images?** This implementation runs Python entry points only. The runner image is an operator-controlled environment setting.

**Can it guarantee that every Python file works?** No. Python version, OS packages, dependencies, permissions, and external services all affect compatibility.

**What is the logo concept?** A friendly bot face framed by a server arch, with a small paper-plane accent and a blue-to-purple gradient. The included `assets/logo.svg` is ready for the README; `assets/profile-logo.png` is a square profile image for Telegram.

---

<div align="center">Built for your next bot, and the one after that. 🤖</div>
