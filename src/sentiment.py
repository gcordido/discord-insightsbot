from connections import get_response
from dotenv import load_dotenv, find_dotenv
from os import environ as env
import json
import logging
from pathlib import Path

logger = logging.getLogger(__name__)

BATCH_SIZE = 25
BATCH_MAX_COMPLETION_TOKENS = 2048
SINGLE_MAX_COMPLETION_TOKENS = 32
SYS_MESSAGES_DIR = Path(__file__).parent / "sys_messages"
SINGLE_SYSTEM_MESSAGE = (SYS_MESSAGES_DIR / "sentiment_single.txt").read_text()
BATCH_SYSTEM_MESSAGE = (SYS_MESSAGES_DIR / "sentiment_batch.txt").read_text()

FILTERED_ROLES = ('Microsoft', 'Admin', 'Moderators')


async def score_messages(client, messages: list[dict]) -> list[dict]:
    """
    Annotate each message dict with a 'sentiment_score' between -1 and 1.
    Filters out messages from Microsoft, Admin, or Moderators roles.
    Uses batched API calls for efficiency.
    """
    filtered = [msg for msg in messages if msg.get('author_role', '') not in FILTERED_ROLES]

    if not filtered:
        return filtered

    # Process in batches
    for i in range(0, len(filtered), BATCH_SIZE):
        batch = filtered[i:i + BATCH_SIZE]
        batch_input = [{"id": j, "content": msg['content']} for j, msg in enumerate(batch)]

        prompt = json.dumps(batch_input)
        try:
            response = await get_response(
                client,
                prompt,
                BATCH_SYSTEM_MESSAGE,
                max_completion_tokens=BATCH_MAX_COMPLETION_TOKENS,
            )
            scores = _parse_batch_response(response, len(batch))
            for j, msg in enumerate(batch):
                msg['sentiment_score'] = scores.get(j)
        except Exception as e:
            logger.warning(f"Batch scoring failed, falling back to individual scoring: {e}")
            await _score_individually(client, batch)

        logger.info(f"Scored batch {i // BATCH_SIZE + 1}/{(len(filtered) + BATCH_SIZE - 1) // BATCH_SIZE}")

    return filtered


def _parse_batch_response(response: str, expected_count: int) -> dict[int, float | None]:
    """Parse batch JSON response into {id: score} mapping."""
    scores: dict[int, float | None] = {}
    # Strip markdown fencing if present
    text = response.strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[-1].rsplit("```", 1)[0].strip()
    try:
        parsed = json.loads(text)
        for item in parsed:
            idx = item.get("id")
            score_val = item.get("score")
            if idx is not None and score_val is not None:
                try:
                    scores[int(idx)] = float(score_val)
                except (ValueError, TypeError):
                    scores[int(idx)] = None
    except (json.JSONDecodeError, TypeError) as e:
        logger.warning(f"Failed to parse batch response as JSON: {e}")
    return scores


async def _score_individually(client, messages: list[dict]) -> None:
    """Fallback: score each message individually."""
    for msg in messages:
        prompt = f"Message: \"{msg['content']}\""
        try:
            score_str = await get_response(
                client,
                prompt,
                SINGLE_SYSTEM_MESSAGE,
                max_completion_tokens=SINGLE_MAX_COMPLETION_TOKENS,
            )
            msg['sentiment_score'] = float(score_str.strip())
        except (ValueError, Exception) as e:
            logger.warning(f"Failed to score message individually: {e}")
            msg['sentiment_score'] = None


def summarize_scores(messages: list[dict]) -> dict:
    """
    Summarize sentiments: returns total messages analyzed, percentage positive/negative/neutral,
    average score, and top positive/negative examples.
    """
    scores = [msg['sentiment_score'] for msg in messages if isinstance(msg.get('sentiment_score'), (int, float))]
    total = len(scores)
    if total == 0:
        return {
            'total': 0,
            'positive_pct': 0.0,
            'negative_pct': 0.0,
            'neutral_pct': 0.0,
            'average_score': 0.0,
            'top_positive_messages': [],
            'top_negative_messages': []
        }
    positive = sum(1 for s in scores if s > 0)
    negative = sum(1 for s in scores if s < 0)
    neutral = sum(1 for s in scores if s == 0)
    sorted_msgs = sorted(messages, key=lambda m: m.get('sentiment_score') if isinstance(m.get('sentiment_score'), (int, float)) else 0, reverse=True)
    return {
        'total': total,
        'positive_pct': positive / total * 100,
        'negative_pct': negative / total * 100,
        'neutral_pct': neutral / total * 100,
        'average_score': sum(scores) / total,
        'top_positive_messages': sorted_msgs[:3],
        'top_negative_messages': sorted_msgs[-3:]
    }
