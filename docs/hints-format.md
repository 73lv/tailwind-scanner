# Narrative hints format

Tailwind can read an **optional, read-only** JSON file of human-written narrative context and match it against the coins it scans.
Set `NARRATIVE_HINTS_PATH=/path/to/feed.json` in `.env` (unset = feature off). The file is re-read on every scan and API call when its
modification time changes. Tailwind never writes to it. Start from [`hints-template.json`](hints-template.json).

## Simple format (use this for your own feed)

```json
{
  "version": 1,
  "metas": ["Post-quantum migration (Big Tech statement; PQC, QUANTUM coins)"],
  "hints": [
    {
      "time": "2026-12-03T05:06+01:00",
      "type": "EARLY",
      "narrative": "Post-Quantum Cat (Big Tech PQC migration statement)",
      "ca": "kQ7v...CBD",
      "mc": 34000,
      "urls": ["https://x.com/someone/status/1234567890123456789"]
    },
    { "time": "2026-12-03T06:24+01:00", "type": "CATALYST", "narrative": "Elon 'upgrade your cryptography' post", "cas": ["kQ7v...CBD"] },
    { "time": "2026-12-03T06:50+01:00", "type": "THESIS_BROKEN", "narrative": "dumped to $72K", "ca": "kQ7v...CBD" },
    { "time": "2026-12-03T08:23+01:00", "type": "SKIPPED", "ca": "HZaq...pump", "note": "paid shill amplification, already past early" }
  ]
}
```

| Field | Meaning |
|---|---|
| `metas[]` | strings: currently active metas / themes. Matching coins heat their theme (+5) and the dashboard header lists them. |
| `time` | ISO 8601 (naive times are read as UTC+1). Hints older than 24h fade, older than 48h are shown as faded and never counted. |
| `type` | `EARLY`, `CATALYST`, `UPDATE` (positive context), `THESIS_BROKEN`, `SKIPPED` (reviewed and passed), `NOTE`. |
| `narrative` | one line: the story / why now. Shown in the coin's "What it is" and "Why now". |
| `ca` / `cas` | token mint address(es). Any address inside `note` or other free text also counts. |
| `ticker`, `mc` | optional: ticker (weak name matching) and market cap at the time. |
| `note` | free text. For `SKIPPED` / `THESIS_BROKEN` it is the reason shown as a risk. |
| `urls` | X (Twitter) post URLs; they become sources. 18-19 digit post ids in `post` / `source` fields are turned into URLs too. |

## The Early memecoin narrative watch log

The same loader also reads the log written by that bot: `alerts[]` (`time` or `at`, `narrative`, `type`, `ca` / `coins` / `lead` / `alt*` / `copies*`, `mc` or `mc_at_alert`,
`source` / `post`), `active_metas[]` (strings), `reviewed_skipped[]` and `deep_dive_covered[]` (`time` + free-text `items` that often contain addresses).
A file may mix both formats.

## How hints are used

* **Strong hint** = the coin's exact address appears anywhere (address fields, or the free text by a base58 / `0x` pattern).
  A fresh `EARLY` / `CATALYST` / `UPDATE` hint counts as **one independent confirmation source** ("Narrative watch").
  `THESIS_BROKEN` caps conviction at Weak; a copy / skipped-for-risk hint lowers conviction by one level; both are shown as risks.
* **Weak hint** = the ticker or full name appears as a whole word in an active meta or a recent alert narrative, the coin launched around the same time or later,
  and the theme agrees. Generic words (SAFE, MOON, CAT ...) never match on the ticker alone. Weak hints are context only, never counted.
* The hint's story fills "What it is / Why now" when CoinGecko has no description, and appears in Sources with its X links.
