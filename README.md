# Telegram Hosting Bot

A Telegram-only bot for storing files in named folders and running Python/JavaScript scripts. The web landing page, HTTP dashboard, and web server have been removed.

## Use

1. Send a file to the bot and reply with a folder name. Reuse the same folder name to add scripts, `requirements.txt`, and supporting files.
2. In **My Files**, tap the folder, then tap **Run** on a `.py` or `.js` file. Other saved files remain visible in that folder.
3. Python packages are installed into a private `.venv` inside that folder. A `requirements.txt` is preferred; otherwise the bot infers imported libraries. JavaScript packages in the same folder are installed from `package.json` without running npm lifecycle scripts. ZIP extraction is path-checked and limited to 50 MB expanded size.

## Setup

- Requires Python 3.11+; Node.js is also installed in the Docker image for JavaScript scripts.
- Set the values from `.env.example` as environment variables. Do not commit real credentials or `.env`.
- Install dependencies with `pip install -r requirements.txt` and start with `python app.py`.
- `render.yaml` defines a Docker background worker (no website or HTTP port). Render's worker plan table does not list a free plan, so choose a worker plan in the dashboard before provisioning: [Render Blueprint plan reference](https://render.com/docs/blueprint-spec#plan).
- Uploaded files and SQLite data are stored in the container filesystem. Configure persistent storage before relying on them across restarts or redeployments: [Render service types](https://render.com/docs/service-types).

## Security

This bot executes user-uploaded scripts. Per-folder virtual environments isolate dependencies, not processes. Scripts share the bot container's operating-system permissions, so only allow trusted users and review scripts before running them. Rotate any bot token or password that has been exposed.
