# OW Shield

Web application firewall and security suite for Odoo. The full description is
on the module page in Odoo (**Apps > OW Shield > Module Info**).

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
