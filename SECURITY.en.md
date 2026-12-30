# Security

[🇫🇷 Français](SECURITY.md) · 🇬🇧 English

## What this repository deliberately does not contain

- no secrets, keys or tokens;
- no Notion database IDs, no real email addresses;
- no personal lists (tracked profiles, employers, targeted organisations): they live in the
  private `config/sources.toml`, passed to the robot through the `SOURCES_TOML` secret;
- no collected data (texts, posts, robot memory).

## Threat model (summary)

| Threat | Assumption | Protection |
|---|---|---|
| Spoofed newsletter from a listed sender | Possible: a Gmail filter sorts by the "From" address | Valid DMARC required, or a DKIM signature from the displayed domain; SPF alone rejected |
| Text crafted to manipulate an AI | Possible in a post or newsletter | Collection uses no AI; text framed as data for Mistral; reply cut to one line, never executed |
| Secret leak | Human error, verbose error message | Secrets given to the robot step only; values masked; gitleaks on full history; push protection |
| Cache read by a pull-request workflow | Possible on a public repository | Memory encrypted (GPG, AES-256), key `MEMOIRE_CLE` or derived from `NOTION_TOKEN` |
| Public logs (Actions tab) | Readable by anyone on a public repository | Counters only; no tracked profile names, even in trial mode |
| Compromised dependency or action | Possible | Pinned hashes, actions pinned by SHA, pip-audit, Dependabot with a 7-day cooldown |
| Malicious XML feed or huge response | Possible | defusedxml, size capped after decompression, timeouts, HTTPS only |
| Stolen Gmail app password | Unlikely, wide impact | See settings below: dedicated mailbox |

## Settings to apply (outside the code)

1. **Memory key**: nothing to do. Without a `MEMOIRE_CLE` secret, the key is derived from `NOTION_TOKEN`; rotating that token only resets the robot memory.
2. **Dedicated Gmail mailbox**: an app password opens the WHOLE mailbox.
3. **Private email on GitHub**: "Keep my email addresses private" and "Block command line pushes that expose my email".
4. **Protect `main`**: pull requests required, checks green, no force push or deletion.
5. **Actions → General**: require approval for all external contributors.
6. **Dependabot security updates** turned on.
7. Two-factor authentication on GitHub, Notion, Google, Apify and Mistral.

## Reporting a problem

Open an issue **without** raw logs, addresses or real configuration.
