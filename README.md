# Discord Insights Bot

A bot designed to extract and summarize feedback from various Discord channels within a Discord server.

## Commands

The following slash commands are available (all must be invoked in the `#insights` channel and require Manage Messages permission):

### `/getmessages <target> [days]`
- **target** (required): The Discord text channel to retrieve messages from. Use a channel mention (e.g., `#general`) or the exact channel name.
- **days** (optional): Number of days back from now to include in the export. Must be a positive integer; defaults to **60**.

Retrieves raw message data (author, content, link, author_role) in JSON format and sends it as an attachment.

### `/summarize <target> [days]`
- **target** (required): The Discord text channel to summarize.
- **days** (optional): Number of days back from now to include in the summary. Must be a positive integer; defaults to **60**.

Fetches messages and uses the AI to generate a markdown summary, capturing key points and trends.

### `/analyze <target> [days]`
- **target** (required): The Discord text channel to analyze for sentiment.
- **days** (optional): Number of days back from now to include in the sentiment analysis. Must be a positive integer; defaults to **60**.

Performs sentiment scoring on each message, outputs a JSON file of scores, and produces a markdown report with:
1. **Sentiment Breakdown** (positive/negative/neutral percentages)
2. **Examples** of outstanding sentiment
3. **Executive Summary** of trends

### `/sentiment <target> [days]`
- **target** (required): The Discord text channel to score.
- **days** (optional): Number of days back from now to include in the sentiment export. Must be a positive integer; defaults to **60**.

Runs a raw sentiment score on each message and returns a JSON attachment of messages with `sentiment_score` values.

### `/new_report`
No parameters.

Builds a consolidated pulse report across multiple predefined channels, covering:
1. **Key Takeaways**
2. **Emerging Themes** (table format)
3. **Sentiment Breakdown & Summary**
4. **Opportunities**

Data is automatically pulled from a static window (this week's Monday at 8AM PST back to two weeks prior).

Reports and JSON outputs are saved under the `generated_files/` directory and returned as attachments in Discord.