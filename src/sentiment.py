from connections import get_response
from dotenv import load_dotenv, find_dotenv
from os import environ as env

async def score_messages(client, messages):
    """
    Annotate each message dict with a 'sentiment_score' between -1 and 1.
    Delete messages where author_role is Microsoft, Admin, or Moderators.
    """
    # Filter out messages from unwanted roles
    filtered = [msg for msg in messages if msg.get('author_role', '') not in ('Microsoft', 'Admin', 'Moderators')]
    for msg in filtered:
        prompt = (
           f"Message: \"{msg['content']}\""
        )
        system_message = """
            You are a sentiment analysis system. You will receive a message and must provide a numeric sentiment score.
            The score should range between -1 and 1, where values closer to -1 imply a very negative sentiment,
            values closer to 0 represent neutral sentiment and those closer to 1 represent very positive.
            Use up to two decimal values for more granularity.
            You should not provide any additional text or explanation, just the score.
            Your sentiment analysis should be focused on product and product alone.
            Respond with a single number."""
        score_str = await get_response(client, prompt, system_message)
        try:
            score = float(score_str.strip())
        except ValueError:
            score = None
        msg['sentiment_score'] = score
    return filtered

def summarize_scores(messages):
    """
    Summarize sentiments: returns total messages analyzed, percentage positive/negative/neutral,
    average score, and top positive/negative examples.
    """
    # Extract numeric scores
    scores = [msg['sentiment_score'] for msg in messages if isinstance(msg.get('sentiment_score'), float)]
    total = len(scores)
    if total == 0:
        return {
            'total': 0,
            'positive_pct': 0,
            'negative_pct': 0,
            'neutral_pct': 0,
            'average_score': 0,
            'top_positive_messages': [],
            'top_negative_messages': []
        }
    positive = len([s for s in scores if s > 0])
    negative = len([s for s in scores if s < 0])
    neutral = len([s for s in scores if s == 0])
    positive_pct = positive / total * 100
    negative_pct = negative / total * 100
    neutral_pct = neutral / total * 100
    average_score = sum(scores) / total
    # Identify top messages
    sorted_msgs = sorted(messages, key=lambda m: m.get('sentiment_score', 0), reverse=True)
    top_positive = sorted_msgs[:3]
    top_negative = sorted_msgs[-3:]
    return {
        'total': total,
        'positive_pct': positive_pct,
        'negative_pct': negative_pct,
        'neutral_pct': neutral_pct,
        'average_score': average_score,
        'top_positive_messages': top_positive,
        'top_negative_messages': top_negative
    }

