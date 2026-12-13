# Free Game Alerts

Personal noncommercial Discord giveaway notifier. Public GitHub repository with default branch `main`, standard Ubuntu runner, every 15 minutes. No paid services needed under current terms.

## Install
1. Create a Discord webhook for your dedicated channel.
2. Register a confidential Twitch application at https://dev.twitch.tv/console/apps (2FA required), using `http://localhost:3000` as the redirect URI. Get the client ID and generate a client secret.
3. Create a public GitHub repository named `free-game-alerts`, initialized with a README, default branch `main`. Upload `main.py`, `config.json`, `seen_games.json`, `requirements.txt`, `test_main.py` and optionally `.gitignore`. Do not upload or commit credentials.
4. Under Settings > Secrets and variables > Actions, add repository secrets `DISCORD_WEBHOOK_URL`, `IGDB_CLIENT_ID`, `IGDB_CLIENT_SECRET`.
5. Create `.github/workflows/check-games.yml` using the supplied workflow file. Ensure Actions is enabled and the workflow can write repository contents. Avoid branch rules that block the workflow from pushing history commits.
6. Actions > Free Game Alerts > Run workflow: choose `test`, then `dry-run`, then `live`. Scheduled runs automatically use `live`. Test sends a clearly labeled test message; dry-run checks the live feed and authenticates to IGDB but sends nothing. `live` may legitimately find no new eligible offers.

## Important behavior
- One alert per identified game forever, not per store or promotion. `seen_games.json` is durable and should not be reset. Reservations are pushed before sending; uncertain deliveries are intentionally not retried. If a run failed after reserving, inspect Discord first. If no alert was posted, edit only that game's entry out of `games` and manually run live; do not reset the entire history. If it posted, leave the reservation in place.
- The strict title matching and paid-value requirement favor precision over coverage. Feed data and classification are not a guarantee of ownership or current price; verify at the claim page. Some claim URLs are GamerPower redirects. No subscription offers are intended to qualify.
- Steam user reviews preferred with 100+ reviews; otherwise IGDB user ratings with 20+ ratings. No rounded-up ratings qualify. Genres from IGDB. GamerPower attribution is included in every real alert.
- GitHub schedules can be delayed or disabled after inactivity. Weekly history commits record successful checks; monitor the Actions tab occasionally. Public repo history and source code are visible to others, but secrets are not.
- Unit tests: `python -m unittest -v test_main.py`. Local tests use mocks; live API and Discord credentials need to be tested in your own repository.
