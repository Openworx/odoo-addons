# OW Shield

Web application firewall and security suite for Odoo. The full description is
on the module page in Odoo (**Apps > OW Shield > Module Info**).

## Setup

**OW Shield > Configuration > Setup** asks five short questions: who gets the
alerts, whether to allow your own address, which blocklists to log, what to
watch at logins, and whether to remind you to go live. Nothing changes before
you press **Finish**, and you can run it again later.

## From learning to live

A new installation only logs. After about a week, open **OW Shield >
Configuration > Settings**:

1. **Suggest Allow List** shows the addresses that would be blocked. Public
   addresses an employee logged in from are selected. An allowed address skips every rule,
   so keep the list short.
2. **Go Live** shows how many requests would be blocked and by which rules,
   and switches to *Enforce*.

## Country database

The world map, **Country Mode** and **Logins From a New Country** need to know
in which country an address is. Choose the source under **Settings > Traffic &
trust > Country Database**:

| Choice | Account | Updated |
|---|---|---|
| Only the file set in odoo.conf (default) | - | By you: `geoip_country_db`, read again after a restart |
| [DB-IP](https://db-ip.com) | None | Every month |
| [MaxMind GeoLite2](https://www.maxmind.com/en/geolite2/signup) | Free: account ID and license key | Every week |

- The download is a file of about 8 MB on the server, one for each Odoo
  database: `<data_dir>/ow_shield/<database>/country.mmdb`. It is not in the
  Odoo database or its backups. When it is missing, for example after a
  restore on another server, it is downloaded again within a day, or at once
  with **Download Now**.
- Looking up an address happens on your server; no visitor address is sent.
- Only OW Shield uses this file. Other parts of Odoo use the one in odoo.conf.
- A failed download is tried again every day. The old file stays in use, and
  after 7 days you get an alert.
- Every firewall manager can read the MaxMind license key in Odoo.
- OW Shield shows the credits that DB-IP and MaxMind ask for. Show them
  yourself when you publish the country data elsewhere.
- The settings and the Go Live window warn when Country Mode would block your
  own address.

## Public blocklists

**OW Shield > Configuration > Public Blocklists** refuses or logs visitors
whose address is on a public list. Two lists are built in and switched off:
Spamhaus DROP for IPv4 and IPv6.

To add a list: choose **New**, enter a name and the `https://` address, and
press **Test & Fetch Now**. That works while the list is still off. Then set
it to **Log only** for a week or so, look in **Logs > Traffic Log** who would
be refused, and only then choose **Block**.

### Suggestions

All of these were loaded with this module on 1 January 2027.

| List | Holds | Networks | Start with | Refresh (hours) |
|---|---|---|---|---|
| Spamhaus DROP (built in) | Hijacked networks and networks run by criminals | 1,768 | Log only, then Block | 24 |
| [FireHOL level 1](https://iplists.firehol.org/?ipset=firehol_level1) | Combination of Spamhaus DROP, DShield and others, made to give few false positives | 4,617 | Log only, then Block | 24 |
| [blocklist.de](https://www.blocklist.de/en/export.html) | Addresses that attacked servers in the last 48 hours | 24,824 | Log only, then Block | 6 |
| [CINS Army](https://cinsscore.com/) | Addresses with a bad reputation at Sentinel IPS | 15,000 | Log only | 24 |
| [ipsum, level 3](https://github.com/stamparm/ipsum) | Addresses on three or more of 30+ other lists | 21,533 | Log only | 24 |
| [Tor exit relays](https://check.torproject.org/torbulkexitlist) | Visitors using the Tor network, most of them harmless | 1,346 | Log only | 24 |

Addresses to enter:

```
https://iplists.firehol.org/files/firehol_level1.netset
https://lists.blocklist.de/lists/all.txt
https://cinsscore.com/list/ci-badguys.txt
https://raw.githubusercontent.com/stamparm/ipsum/master/levels/3.txt
https://check.torproject.org/torbulkexitlist
```

- One or two lists are enough: they overlap a lot. FireHOL level 1 already
  holds Spamhaus DROP.
- The refresh hours are our advice, except for Spamhaus, which refuses
  servers that download more than once an hour.
- Apart from Spamhaus, which is free for any use, these publishers do not
  clearly state their terms for companies. Check them before you rely on a
  list.
- Lists of single addresses block everybody behind a shared address, such as
  a mobile network or an office. Add your own office and your suppliers to
  **Block & Allow List** as *Allow*; that always wins.

### CrowdSec

CrowdSec offers its lists as a
[raw IP list](https://docs.crowdsec.net/u/integrations/rawiplist). You need an
account; the free plan allows 3 lists and one download per 24 hours.

1. Create a *Raw IP List* integration in the CrowdSec Console.
2. Enter the address with the generated login in it:
   `https://LOGIN:PASSWORD@admin.api.crowdsec.net/v1/integrations/ID/content`
   (write special characters in the password as `%40` and so on).
3. Set the refresh to 24 hours.

Every firewall manager can read this login in Odoo. This setup follows the
CrowdSec documentation and has not been tried with a real account.

### Limits

- Plain text with one address or network per line (`#` and `;` start a
  comment), or the JSON format of Spamhaus DROP.
- At most 50,000 networks and 5 MB per list.
- Private networks and very wide ones are skipped.
- A list is downloaded at most once an hour, also with the button.

## Scanners and floods

**OW Shield > Configuration > Settings > Scanners and floods** watches for an
address that triggers no rule but behaves like a scanner:

| Setting | Default | Meaning |
|---|---|---|
| Action | Log only | *Block* refuses the address for a while, in the Enforce mode |
| Missing pages (404) | 40 in 5 minutes | 0 = no limit |
| Requests per minute | 300 | 0 = no limit, otherwise at least 60 |

Logged-in employees, allowed addresses, images and style files do not count.

Look in **Logs > Traffic Log** for *too many missing pages* and *too many
requests* before you choose *Block*. Three kinds of visitors can show up there
without doing harm: search engines that still know your old pages, an office
where everybody shares one address, and programs that use the Odoo API. Put
the last two on the **Block & Allow List** as *Allow*.

Scanners that give their name are recognised without counting, by the rule
*Attack tooling user agent*: Nikto, sqlmap, Nuclei, Nmap, ffuf, gobuster,
feroxbuster, httpx, WPScan, ARTEX and others. In the Enforce mode they are
refused at their first request. A name is easily changed: recent versions of
Nikto and Nuclei can pass for a browser, and ARTEX only says who it is when its
user switches that on. The counting above is what is left to notice those.

The limit on requests is approximate: it is counted in steps of up to 20 for
each worker process.

## Logins

Under **Watch critical changes** in the same settings. Alerts go to **Logs >
Security Events**, and by e-mail and chat from the severity you chose.

- **Logins From a New Country** (on): a user with backend access logs in from
  a country they did not use in the past year. It needs a
  [country database](#country-database). The first login of a user sets the starting
  point. A VPN counts as the country it ends in.
- **Leaked Administrator Passwords** (off): when an administrator logs in with
  a password, the server asks [Have I Been
  Pwned](https://haveibeenpwned.com/API/v3#PwnedPasswords) in the background
  whether that password is in a public data leak. Only the first 5 characters
  of its SHA-1 hash leave the server. You get a reminder every 7 days until it
  is changed; the login is never refused. Logins with an API key, a passkey or
  an LDAP password are not checked.

## Alert channels

**OW Shield > Configuration > Alert Channels** decides who hears about blocks
and critical changes: e-mail addresses, ntfy, Mattermost, Slack, Google Chat
and webhooks. Every channel has a button to send a test message.

- Without an active e-mail channel, all administrators get the e-mails. The
  first e-mail channel ends that.
- Recovery links are only sent by e-mail, never to a chat.
- A **webhook** gets every alert as an HTTP POST with JSON, for your own
  software or a service such as n8n or Zapier. An access token, if you enter
  one, is sent as `Authorization: Bearer <token>`. Any 2xx answer counts as
  delivered. Without an answer, or with 401, 403, 404, 408, 429 or 5xx,
  OW Shield tries again for 24 hours; any other answer drops the alert.

  ```json
  {"source": "ow_shield", "database": "prod", "url": "https://odoo.example.com",
   "severity": "high", "title": "OW Shield: ...", "message": "..."}
  ```

  Title and message can hold names chosen by an attacker: show them as plain
  text.
- The address that used to be under Settings becomes an e-mail channel when
  you upgrade to 19.0.1.3.0.
