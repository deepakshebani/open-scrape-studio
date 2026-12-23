# Security

**Report a problem privately:** [open a private report](https://github.com/deepakshebani/open-scrape-studio/security/advisories/new). Please do not open an issue for it. The newest version is the one that gets fixed.

## If somebody's data or a key got in here

Tell me in a private report where it is, without repeating it. I take it out of the history and ask GitHub to remove its copies, those of pull requests too. A key that was public for a moment is no longer secret: make a new one at once.

## What Scrape Studio protects

- The console answers on this computer only, and only to pages of its own.
- Other programs come in through one door (`/v1` and `/mcp`), with a key that belongs to one project and can be taken back. Of the key only a SHA-256 is kept. Rows about people never leave through that door.
- A web address that a program or a page names is never followed into your own network, unless you start the studio with `SCRAPE_STUDIO_PRIVATE=1`.
- Keys of your connections lie in your data folder, readable for you only, and are never shown again or written to a log.
- What a website says is data. It is shown as text and never run.

## What it cannot protect

Tools and connections that you put in your data folder run with all your rights: only use files that you have read. `serve --share` speaks plain HTTP: put it behind something that speaks HTTPS when others can listen on that network.
