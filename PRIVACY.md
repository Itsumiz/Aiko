# Privacy Policy

*Last updated: December 28, 2026*

This policy explains what data **Kazehara Aiko** ("Aiko") processes and stores when used in a Discord server or via User-Installed commands.

## Data Stored in SQLite

Aiko stores only the minimum operational state required for configured features:

- **Server configuration**: Guild IDs, custom command prefixes, log channel IDs and enabled event toggles, mod-log channel IDs, self-role panel definitions, ticket settings/topics, welcome/auto-role settings, starboard config, Auto-Mod rules/bypasses, Temp VC settings, and sticky messages.
- **Moderation**: Case numbers, target/moderator user IDs, action type, reason, duration, timestamps, and warnings.
- **Tickets**: Ticket channel IDs, opener/staff user IDs, topic, priority, open/close reasons, timestamps, and ticket blacklist entries. Transcripts are generated on demand from channel history and are not stored in Aiko's database.
- **Community features**: Server tags, suggestions and user votes, active/ended giveaway entries and winners, starboard post mappings, and personal timed reminders (deleted automatically upon delivery or cancellation).
- **Persistent UI**: Message IDs, channel IDs, and minimal view state needed to keep interactive panels working after restarts.

## Ephemeral In-Memory Data

- **Snipe cache**: Up to 10 recently deleted messages per active channel (capped at 250 channels in an LRU cache, truncated to 1,800 characters). Cleared automatically on restart, channel deletion, or LRU eviction; never written to disk.
- **User-installed commands**: Commands run in DMs, group chats, or external servers (`Quote`, `Avatar`, `Banner`, `User Info`, `Extract Media`, `Inspect Raw`, `Bookmark`, `/timestamp`, `/snowflake`, `/color`, `/roll`, `/choose`) are **not** logged or stored in the database.

## Data Sharing & Retention

- Data is never sold, rented, or shared with third parties.
- Configuration and records remain in the bot's SQLite database until removed by server staff (e.g. deleting tags, warnings, cases, or tickets) or upon deletion request.

## Data Removal Requests

Server owners or users may request deletion of their server's or user's stored data by opening an issue at [github.com/Itsumiz/Aiko/issues](https://github.com/Itsumiz/Aiko/issues) or contacting the bot owner on Discord.
