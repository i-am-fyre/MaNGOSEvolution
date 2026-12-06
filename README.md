<p align="center">

  <a href="https://github.com/i-am-fyre/MaNGOSEvolution" target="_blank">
    <img alt="mangos-evolution-banner" height="150" alt="Mangos Evolution Banner" src="/img/logo/banner/mangos_evolution_banner.svg"/>
  </a>
</p>
<p align="center">
  <a href="https://discord.gg/CzXcBXq">
    <img src="https://img.shields.io/discord/286167585270005763?label=Discord&logo=Discord&logoColor=ffffff&style=for-the-badge" alt="Discord">
  </a>
</p>

MaNGOS Evolution moves your players to the next expansion. It migrates a MaNGOS character database to the next core, for example from MaNGOS Zero (1.12.1) to MaNGOS One (2.4.3), or straight on through MaNGOS Two (3.3.5a) and MaNGOS Three (4.3.4) to MaNGOS Four (5.4.8). Characters, items, guilds, mail and auctions carry over, the way they did on retail when an expansion launched. Your community keeps its progress instead of starting over.

> [!WARNING]
> **MaNGOS Evolution is highly experimental, every step of it.** That includes the steps marked "works" below. They have been tested against the official database schemas and a handful of real databases, but not yet on live servers with real players. Always migrate a copy, keep your own backups, and log in with a few characters before you open the new realm.
>
> **We want your feedback**, both what went well and what didn't. Open an [issue](https://github.com/i-am-fyre/MaNGOSEvolution/issues) and attach the report from `reports/`, or post in #mangos-tools on [Discord](https://discord.gg/CzXcBXq). Every migration tried on a different realm teaches us something.

| Step | Status |
| --- | --- |
| M0 (1.12.1) to M1 (2.4.3) | **Experimental, works.** Tested against the official schemas and a real 900-character database. It still needs in-game testing on a MaNGOS One server. |
| M1 (2.4.3) to M2 (3.3.5a) | **Experimental, works.** Tested against the official schemas, the same 900 characters after their move to M1, and two community databases. It still needs in-game testing on a MaNGOS Two server. |
| M2 (3.3.5a) to M3 (4.3.4) | **Experimental, works.** Tested against the official schemas, the same 900 characters after their move to M2, a copy with tokens, honor, talents, glyphs and keys added, and the chain from M0. It still needs in-game testing on a MaNGOS Three server. |
| M3 (4.3.4) to M4 (5.4.8) | **Experimental, limited.** MaNGOS Four itself is in an early stage, and some things cannot be carried over yet, talents among them. [Read the MaNGOS Four section](#mangos-four-m3-to-m4-read-this-first) before you use it. Tested against the official schemas, a 905-character MaNGOS Three database and the chain from M0. It has not been tested in game. |

# How it works :gear:

1. **Checks first.** The tool confirms the source really is a character database of the core you name, that it has the newest database updates of that core, and that the server is stopped. It then lists anything that cannot be carried over before it changes anything.
2. **Backs up** the source with `mysqldump`.
3. **Builds a fresh character database for the new core** from its official scripts (for example [mangosone/database](https://github.com/mangosone/database)), the same way their installer does.
4. **Copies and converts** every table. The source database is only ever read, never changed.
5. **Validates the result.** Every item must have the layout the new core accepts, and no rows may lose their parent.
6. **Writes a report** to `reports/` listing what was copied, converted, reset or left out, and why.

Copying tables is not enough on its own. Items, explored zones and other data are stored as packed number lists whose layout changes every expansion. The new core deletes an item whose data has the wrong length the first time its owner logs in. This tool rewrites each of those lists into the new core's layout.

To skip an expansion, name both ends (`--from 0 --to 3`). The steps run one after the other, and the databases in between (`<target>_m1`, `<target>_m2`) stay for inspection.

## What happens to your players' data (M0 to M1)

**Carried over:** characters (level, gold, location, reputation, skills, spells, quests, action bars, explored map, flight paths), every item (bags, bank, equipped, mail, auctions), enchantments, pets, guilds and ranks, friends lists, mail, auctions, guild charters, GM tickets, and playerbot data.

**Converted:**
- Item data is rewritten to the 2.4.3 layout. Random-property enchantments ("of the Bear") move to the slots TBC uses.
- Vanilla PvP ranks become the matching titles, which is what Blizzard did. Lifetime honorable kills carry over.
- Items Blizzard renumbered in 2.0 keep existing under their new ID, for example Dented Buckler 1166 becomes 17183.
- Explored zones, flight paths and guild charters get the TBC format.
- Spell ranks that TBC merged, such as Scorpid Sting rank 2, become the rank TBC kept, on action bars too.
- Bags and quivers with a stack count above 1, which playerbots leave behind, get a count of 1. MaNGOS One would otherwise refuse unique ones at login and mail them away with everything inside. Stacks that were valid in vanilla but are bigger than TBC allows (Shredder Operating Manual pages) are left alone. MaNGOS One splits them over free bag slots.

**Reset, like an expansion launch:**
- Talents. Players get a free respec on first login, as Blizzard did in 2.0.1. With `--keep-talents`, characters instead keep the talents that still form a legal TBC tree, and the points that don't fit are refunded.
- Raid and dungeon lockouts, respawn timers, world events, buffs and cooldowns.
- Characters who were inside an instance, a battleground, on a ship or in flight are moved to their hearthstone location.

**Left out, and listed in the report:**
- Items that do not exist in the new world database. Auctions of such items are cancelled and the bid is mailed back. With `--keep-removed-items`, items the TBC client still knows are kept instead, by copying their templates from the old world database into the new one.
- Quests that do not exist in the new world database.
- Vanilla talent spells that are no longer talents, and spells TBC removed.
- Spells that came with a talent the character does not have, such as Mortal Strike rank 3 without the Mortal Strike talent (playerbots learn every rank a trainer has). A character who has the talent keeps them: MaNGOS One's own talent reset takes care of them and gives them back when the talent is learned again.
- Items whose data was already corrupt, and items whose template exists in neither world database. MaNGOS Zero deletes those too.
- Rows that already pointed at an item or mail that no longer exists: inventory rows, mail items, auctions and gift wrappings. MaNGOS One would ignore them or delete them at startup. Mail items left behind by deleted mail could otherwise turn up in a later mail. Bids on such auctions are mailed back.

**Players are told.** Every character whose talents were reset or who lost items finds a letter in their mailbox ("Welcome to The Burning Crusade"). It explains the reset and lists the removed items, with their sell price attached. Items the old core could not load either are not listed. The letter stays for 90 days.

## What happens to your players' data (M1 to M2)

**Carried over:** everything listed for M0 to M1, plus the guild bank, arena teams, honor and arena points, battleground statistics and groups. Achievements need no migration: MaNGOS Two checks every character's achievements each time it loads them, so players earn what they already qualify for, as on retail when 3.0.2 arrived.

**Converted:**
- Item data is rewritten to the 3.3.5a layout. Random-property enchantments move one slot up, past WotLK's new prismatic socket. Letters copied from the mail keep their text, which MaNGOS Two stores with the item.
- Badges of Justice and marks of honor move to the new currency tab, as they did on retail in 3.0.2. A character's stacks of one token become one stack.
- Titles, flight paths and drunkenness get the WotLK format. Raid groups stay raids.
- Spell ranks that WotLK merged, such as Fade rank 3, become the rank WotLK kept, on action bars too.
- Items an earlier tool copied from MaNGOS Zero without converting them still have the vanilla layout. They are recognised by their length and converted as well, instead of being lost.
- TBC talents that became normal spells in WotLK, such as Blessing of Kings and Shield Slam, are kept.

**Reset, like an expansion launch:**
- Talents. MaNGOS Two keeps talents in their own table and would leave TBC talents behind as free spells, so they are all taken out. With `--keep-talents`, the TBC talents that still form a legal WotLK tree go into that table instead, and the points that don't fit are refunded. Spells that came only with a talent (higher ranks of a talent ability, spells a talent teaches) are removed with it. MaNGOS Two's trainers teach those ranks again once the character has the talent.
- Raid and dungeon lockouts, respawn timers, world events, buffs and cooldowns. Characters inside an instance, a battleground, on a ship or in flight go to their hearthstone location.

**Left out, and listed in the report:**
- Items that do not exist in the MaNGOS Two world database. Their owners get the sell price by letter; for items in a guild bank it goes to the guild bank's gold.
- Skills WotLK removed, such as Poisons, and spells WotLK removed.
- Rows already pointing at items or mail that no longer exist, as for M0 to M1.
- Playerbot tables MaNGOS Two has no place for (custom strategies, guild names and tasks). Bot characters carry over as ordinary characters, and MaNGOS Two keeps its own bot name list. The source database keeps everything for a later playerbot port.

**Players are told** in a "Welcome to Wrath of the Lich King" letter, the same way as for M0 to M1.

## What happens to your players' data (M2 to M3)

**Carried over:** everything listed for M1 to M2, plus the guild bank, achievements, equipment sets and calendar. Gold columns become 64-bit in Cataclysm, so nothing is cut off.

**Converted, the way retail did it in patch 4.0.1:**
- Item data is rewritten to the 4.3.4 layout. Random-property enchantments go to the slots MaNGOS Three itself uses: slots 11 to 13 for "of the Bear" items, 10 to 12 for random suffixes.
- **Currencies.** Badges, emblems and marks of honor leave the bags and become currencies (`character_currencies`). The rates are retail's, from [warcraft.wiki.gg](https://warcraft.wiki.gg/wiki/Patch_4.0.1):
  - **Justice Points:** 11.58 per Emblem of Triumph or Emblem of Frost.
  - **Honor Points:** the old honor points ×0.024, arena points ×0.85, battleground marks ×2.976, Wintergrasp marks ×19.08, Stone Keeper's Shards ×1.6 and Venture Coins ×3.
  - **Gold:** 1g 83s 30c per Badge of Justice and 5g 50s per Emblem of Heroism, Valor or Conquest, by letter.
  - **Above the cap:** both point currencies stop at 4,000. The rest is paid in gold, at 47s 50c per Justice Point and 35s per Honor Point (retail's later 4.0.3 rule).
  - **Unchanged:** Champion's Seals and the Dalaran Jewelcrafter's and cooking tokens become the same currency in MaNGOS Three.
- **Keys.** MaNGOS Three has no keyring and no currency tab. It would never load an item left there, so keys, and tokens without a conversion, are mailed to their owners.
- Titles, explored zones and flight paths get the Cataclysm format.
- **Spell ranks.** Cataclysm kept only the first rank of most spells. Every character keeps the spell, as that rank, on action bars too.

**Reset, like an expansion launch:**
- **Talents.** The trees were redesigned, so every talent is reset, and `--keep-talents` is not offered for this step. Hunter pet talents are reset as well. Spells that came only with a talent are removed with it.
- **Glyphs.** Cataclysm brought prime, major and minor glyphs, so glyphs are removed. Players choose them again in their talent pane.
- Lockouts, respawns, buffs and cooldowns, as before.

**Left out, and listed in the report:**
- Skills Cataclysm removed (Lockpicking became a spell), and spells Cataclysm removed.
- Arena team charters: MaNGOS Three only has guild charters. The charter items stay.
- The daily random battleground bonus, and battleground statistics MaNGOS Three has no table for.

**Players are told** in a "Welcome to Cataclysm" letter how much Justice and Honor they got. The gold is attached, and the letter also covers the talent and glyph reset and any removed items.

## MaNGOS Four (M3 to M4): read this first

> [!CAUTION]
> **MaNGOS Four is in an early stage of development, and so is this step.** The core cannot load some character data yet, so this migration leaves that data out. Your players will notice. This step converts what MaNGOS Four can use today, and we expect to revisit it as MaNGOS Four improves. Don't open a MaNGOS Four realm to players without testing it yourself first.

What MaNGOS Four cannot take yet (as of its code and database in late 2026), and what happens instead:

| Limitation | What the migration does |
| --- | --- |
| **No talents or specializations.** MaNGOS Four does not load talent data and has no specializations. It would delete every saved talent at login. | Every talent is left out (`character_talent`), and so are the spells that came only with a talent. Players cannot choose talents on MaNGOS Four until the core supports them. The spells a Cataclysm talent tree gave (Mortal Strike for Arms, and so on) are kept, because MaNGOS Four could not give them back. |
| **Items hold 13 enchantment slots, not 15.** MaNGOS Four's own code still expects 15, so its slots 13 and 14 overlap the random-property and durability fields. | The third stat of an "of the Bear" item, or the fourth of a random suffix, has nowhere to go and is left out (the report counts them). The core also reads those overlapping fields as enchantments, for every item, including the ones it creates itself. That is a core bug the migration cannot fix. |
| **No playerbots.** MaNGOS Four has no playerbot code. | Bot characters carry over as ordinary characters. The playerbot tables MaNGOS Four lacks are left out and stay in your MaNGOS Three database. |
| **Not tested in game.** | Nobody has logged in to a migrated character on MaNGOS Four yet. Please tell us what you find. |

What changes the way retail did it in patch 5.0.4:
- **Currencies.** Valor Points become Justice Points and Conquest Points become Honor Points, one for one. The wiki gives no ratio, and both are point currencies. Above 4,000, the rest is paid in gold (47s per Justice Point, as in 5.0.5, and 35s per Honor Point). Chef's Awards become Epicurean's Awards.
- **Resets.** Glyphs are reset (prime glyphs were removed). Hunter pet talents are reset, since pets got specializations instead.
- **Removed skills and spells.** The talent-tree skill lines (Arms, Combat, Protection and others) and spells Mists of Pandaria removed are left out.
- Item data gets the 5.4.8 layout, and explored zones and flight paths get the larger Mists of Pandaria size.

**Players are told** in a "Welcome to Mists of Pandaria" letter. It says their talents were reset and that the realm cannot offer the new talents yet.

# Getting started :1234:

You need:
- Python 3.9 or newer
- `git`
- the MySQL or MariaDB command-line tools (`mysql` and `mysqldump`)
- the **world database of the new core, already installed** (e.g. `mangos1`)

On Linux:
```bash
sudo apt-get install git python3 python3-venv mariadb-client
git clone https://github.com/i-am-fyre/MaNGOSEvolution
cd MaNGOSEvolution
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

On Windows (PowerShell), with Python and MariaDB or MySQL installed. The tools are found automatically in `C:\Program Files\MariaDB*\bin` or `C:\Program Files\MySQL\...`:
```powershell
git clone https://github.com/i-am-fyre/MaNGOSEvolution
cd MaNGOSEvolution
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
```

## Before you migrate

1. **Stop the old server.** The tool refuses to run while characters are flagged online.
2. Make sure the old character database has all of its core's database updates (start the old server once, or apply the official updates). The tool refuses an outdated database, because data stored the old way would be lost.
   - MaNGOS One's update 22.6.1 (`remove_item_text`) fails if the database already has `item_instance_old`, `item_text_old` and `mail_old` tables, for example from an earlier attempt that failed. Check that those three tables are empty. If they are, drop them and apply the updates again. If they hold rows, that earlier attempt moved your items and mail into them. Restore your backup instead, or ask on Discord.
3. Install the world database of the new core. The new realm needs it anyway, and the tool uses it to check which items and quests still exist.
4. Do a dry run first and read the report:
   ```bash
   python main.py --from 0 --to 1 --source-chars character0 --target-chars character1 --dry-run
   ```

## Migrating

Run `python main.py` for the interactive menu, or use flags:

```bash
python main.py --from 0 --to 1 --source-chars character0 --target-chars character1 \
               --source-world mangos0 --world mangos1
```

The new database (`character1` above) must not exist yet. To fill an existing **empty** one, add `--use-existing`. Other options:

| Option | What it does |
| --- | --- |
| `--dry-run` | Only run the pre-flight checks and write the report. |
| `--yes` | Continue after pre-flight warnings without asking. |
| `--no-backup` | Skip the `mysqldump` backup of the source. |
| `--highest-title-only` | Give only the title of the highest PvP rank, not every rank up to it. |
| `--ignore-online` | Run although characters are flagged online, e.g. a stale flag after a crash. |
| `--allow-broken-items` | Leave out items whose data is corrupt instead of stopping. |
| `--keep-talents` | Keep the talents that still fit the new talent trees, and refund the rest, instead of resetting every talent. |
| `--keep-removed-items` | Keep items the new expansion removed by copying their templates into the new world database. Only items the new client knows are kept. This is the only option that writes to a world database. The report gives the `DELETE` statement to undo it. If you later reinstall the world database, the copied templates are lost, and the server deletes those items when their owners log in. |
| `--source-world mangos0` | The old core's world database. It recognises renumbered items and gives the names and sell prices for the letters. |
| `--db-repo 1=PATH` | Use a local copy of `mangosone/database` instead of cloning it into `./migrate`. |
| `--mysql-bin DIR` | Folder with `mysql` and `mysqldump` if they are not found automatically. |
| `--realmd realmd --realm-id 2` | Afterwards, update the shared realm database (see below). |

The password is asked for, or read from `--password` or the `MANGOS_EVO_PASSWORD` environment variable. When nobody can type it (a scheduled or scripted run), the default `mangos` is tried. It is passed to `mysql` and `mysqldump` through a temporary option file, never on the command line.

## After migrating

1. Point the new server's `CharacterDatabaseInfo` (in `mangosd.conf`) at the new database.
2. All cores share one realm database, so accounts need no migration. Players do need to be allowed the new expansion. Pass `--realmd realmd --realm-id <id>` (or answer yes at the end of the interactive run). That raises `account.expansion` for everyone with a migrated character and refreshes the character counts in the realm list. `realmd` is backed up first.
3. Log in with a few characters and check their bags, bank, mail, guild and titles (and from MaNGOS Two on, the currency tab). In the mangosd log, look for "broken item", "unknown item" or "talent spell". Please report anything odd.

# Highly experimental :test_tube:

MaNGOS Evolution is a work in progress, and every step of it is experimental. The source database is never modified and a backup is made by default. Still, test on a copy and keep your own backups. Any data loss is not the fault of the community or contributors. **Use at YOUR own risk!**

Feedback is what moves this project forward. Please tell us what worked and what didn't, even if the migration went fine: which step you ran, how many characters, and anything that looked wrong in game. The report in `reports/` lists what was converted and left out. Attaching it to an [issue](https://github.com/i-am-fyre/MaNGOSEvolution/issues) helps most.

# For contributors :wrench:

```
main.py                     interactive menu / command line
lib/runner.py               checks, backup, new database, copy, validation, report
lib/engine.py               schema-driven copy engine (tables both versions share need no code)
lib/migration/expansion.py  what every expansion step does: items, talents, letters, orphans, ...
lib/migration/m0tom1.py     everything special about M0 to M1
lib/migration/m1tom2.py     everything special about M1 to M2
lib/migration/m2tom3.py     everything special about M2 to M3 (currencies, keyring, Cataclysm resets)
lib/migration/m3tom4.py     everything special about M3 to M4, and what MaNGOS Four cannot load yet
lib/formats/                packed data converters and per-core facts (each cites the core source file)
lib/data/                   talent trees, removed spells, client items, skills and currencies per core,
                            built from the client DBC and DB2 files by tools/build_game_data.py
```

To add a step, subclass `ExpansionStep` and add a `Rule` only for tables that need more than what it already does. Every table that doesn't need one is copied automatically. Put the core's numbers in `lib/formats/versions.py` and the item converter in `lib/formats/item_data.py`, add the core's client data to `tools/build_game_data.py`, then register the step in `lib/migration/__init__.py`.

Run the tests with `pip install -r requirements-dev.txt` and `python -m pytest`. The end-to-end tests need a MySQL/MariaDB server and the official database repos. They create and drop their own `mevo_test_*` databases and never touch any others:

```bash
MEVO_TEST_DB=1 MEVO_DB_REPO_0=path/to/mangoszero-database MEVO_DB_REPO_1=path/to/mangosone-database \
    MEVO_DB_REPO_2=path/to/mangostwo-database MEVO_DB_REPO_3=path/to/mangosthree-database \
    MEVO_DB_REPO_4=path/to/mangosfour-database python -m pytest
```

A step's end-to-end test is skipped unless the database repos it needs are given. The world databases `mangos0` to `mangos4` must be installed (they are only read).

# Support :computer:

## Ask a question about MaNGOSEvolution :question:

You can ask questions, and participate in discussions about MaNGOSEvolution in the official MaNGOS Discord channel (Use the #mangos-tools channel!).

<a href="https://discord.gg/CzXcBXq">
<img src="https://img.shields.io/discord/286167585270005763?label=Discord&logo=Discord&logoColor=ffffff&style=for-the-badge" alt="Discord">
</a>

## Create a bug report :bug:

If you observe an error or encounter a bug, please create an issue on the GitHub repository. You can use the GitHub issue tracker to [submit a bug report](https://github.com/i-am-fyre/MaNGOSEvolution/issues/new?assignees=&labels=bug&template=bug_report.md&title=%5B%3Abug%3A%5D+). Please attach the report from `reports/`. All bug reports are valuable and will help all MaNGOSEvolution users.

## Submit a feature request :sparkles:

If you want to suggest a new feature, please create an issue on the GitHub repository. You can use the Github issue tracker to [submit a feature request](https://github.com/i-am-fyre/MaNGOSEvolution/issues/new?assignees=&labels=enhancement&template=feature_request.md&title=%5B%3Asparkles%3A%5D+).

If you find a similar feature request, feel free to leave a "thumbs up" to show support.

# Contributing :tada:

MaNGOSEvolution is an open-source project. Our goal is to build on the MaNGOS platform to enhance community experiences and promote the work of our hard working developer teams. We are committed to a fully transparent development process and appreciate highly any contributions. Whether you are helping us fix bugs, proposing new features, improving our documentation or spreading the word - we would love to have you as part of the MaNGOSEvolution community.

## Contributors :people_holding_hands:

<table>
  <tr>
    <td align="center"><a href="https://github.com/i-am-fyre/"><img src="https://avatars.githubusercontent.com/u/58180427?v=4?s=100" width="100px;" alt=""/><br /><sub><b>Fyre</b></sub></a><br /><a href="https://github.com/i-am-fyre/MaNGOSEvolution/commits?author=i-am-fyre" title="Code">💻</a></td>
  </tr>
</table>
