"""Tests for shared helpers and sentiment utilities."""
import sys
import os
import pytest
from datetime import timezone
from unittest.mock import AsyncMock, patch

# Add src to path for imports
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'src'))


class TestParseDateRange:
    """Tests for parse_date_range helper."""

    def test_valid_range(self):
        from main import parse_date_range
        start, end = parse_date_range("01-15-2025 to 02-15-2025")
        assert start.month == 1
        assert start.day == 15
        assert start.year == 2025
        assert end.month == 2
        assert end.day == 15
        assert end.hour == 23
        assert end.minute == 59

    def test_none_returns_default_60_days(self):
        from main import parse_date_range
        start, end = parse_date_range(None)
        diff = end - start
        assert 59 <= diff.days <= 61

    def test_custom_default_days(self):
        from main import parse_date_range
        start, end = parse_date_range(None, default_days=30)
        diff = end - start
        assert 29 <= diff.days <= 31

    def test_invalid_format_raises(self):
        from main import parse_date_range
        with pytest.raises(ValueError):
            parse_date_range("not-a-date")

    def test_missing_separator_raises(self):
        from main import parse_date_range
        with pytest.raises(ValueError):
            parse_date_range("01-15-2025")

    def test_returns_utc(self):
        from main import parse_date_range
        start, end = parse_date_range("06-01-2025 to 06-30-2025")
        assert start.tzinfo == timezone.utc
        assert end.tzinfo == timezone.utc


class TestGetStaticRange:
    """Tests for get_static_range date math."""

    def test_returns_tuple(self):
        from main import get_static_range
        result = get_static_range(14)
        assert isinstance(result, tuple)
        assert len(result) == 2

    def test_window_width(self):
        from main import get_static_range
        start, end = get_static_range(14)
        diff = end - start
        assert diff.days == 14

    def test_end_is_monday_8am_pst(self):
        from main import get_static_range
        _, end = get_static_range(7)
        from zoneinfo import ZoneInfo
        end_pst = end.astimezone(ZoneInfo("America/Los_Angeles"))
        assert end_pst.weekday() == 0  # Monday
        assert end_pst.hour == 8

    def test_returns_utc(self):
        from main import get_static_range
        start, end = get_static_range(14)
        assert start.tzinfo is not None
        assert end.tzinfo is not None


class TestSummarizeScores:
    """Tests for summarize_scores pure function."""

    def test_empty_list(self):
        from sentiment import summarize_scores
        result = summarize_scores([])
        assert result['total'] == 0
        assert result['positive_pct'] == 0.0

    def test_all_positive(self):
        from sentiment import summarize_scores
        msgs = [
            {'content': 'great', 'sentiment_score': 0.8},
            {'content': 'awesome', 'sentiment_score': 0.5},
        ]
        result = summarize_scores(msgs)
        assert result['total'] == 2
        assert result['positive_pct'] == 100.0
        assert result['negative_pct'] == 0.0

    def test_mixed_scores(self):
        from sentiment import summarize_scores
        msgs = [
            {'content': 'good', 'sentiment_score': 0.5},
            {'content': 'bad', 'sentiment_score': -0.5},
            {'content': 'meh', 'sentiment_score': 0.0},
        ]
        result = summarize_scores(msgs)
        assert result['total'] == 3
        assert abs(result['positive_pct'] - 33.33) < 1
        assert abs(result['negative_pct'] - 33.33) < 1
        assert abs(result['neutral_pct'] - 33.33) < 1

    def test_none_scores_excluded(self):
        from sentiment import summarize_scores
        msgs = [
            {'content': 'good', 'sentiment_score': 0.5},
            {'content': 'unknown', 'sentiment_score': None},
        ]
        result = summarize_scores(msgs)
        assert result['total'] == 1

    def test_top_messages(self):
        from sentiment import summarize_scores
        msgs = [
            {'content': 'a', 'sentiment_score': 0.9},
            {'content': 'b', 'sentiment_score': -0.9},
            {'content': 'c', 'sentiment_score': 0.1},
        ]
        result = summarize_scores(msgs)
        assert result['top_positive_messages'][0]['content'] == 'a'
        assert result['top_negative_messages'][-1]['content'] == 'b'

    def test_average_score(self):
        from sentiment import summarize_scores
        msgs = [
            {'content': 'a', 'sentiment_score': 0.5},
            {'content': 'b', 'sentiment_score': -0.5},
        ]
        result = summarize_scores(msgs)
        assert result['average_score'] == 0.0


class TestParseBatchResponse:
    """Tests for _parse_batch_response."""

    def test_valid_json(self):
        from sentiment import _parse_batch_response
        response = '[{"id": 0, "score": 0.5}, {"id": 1, "score": -0.3}]'
        result = _parse_batch_response(response, 2)
        assert result[0] == 0.5
        assert result[1] == -0.3

    def test_markdown_fencing(self):
        from sentiment import _parse_batch_response
        response = '```json\n[{"id": 0, "score": 0.5}]\n```'
        result = _parse_batch_response(response, 1)
        assert result[0] == 0.5

    def test_invalid_json_returns_empty(self):
        from sentiment import _parse_batch_response
        result = _parse_batch_response("not json", 1)
        assert result == {}

    def test_partial_response(self):
        from sentiment import _parse_batch_response
        response = '[{"id": 0, "score": 0.5}]'
        result = _parse_batch_response(response, 3)
        assert 0 in result
        assert 1 not in result


class TestScoreMessagesFiltering:
    """Tests for role filtering in score_messages."""

    @pytest.mark.asyncio
    async def test_filters_microsoft_role(self):
        from sentiment import score_messages
        msgs = [
            {'content': 'hello', 'author_role': 'Microsoft'},
            {'content': 'world', 'author_role': 'User'},
        ]
        mock_client = AsyncMock()
        with patch('sentiment.get_response', new_callable=AsyncMock, return_value='[{"id": 0, "score": 0.5}]') as mock_get:
            result = await score_messages(mock_client, msgs)
        assert len(result) == 1
        assert result[0]['content'] == 'world'
        assert mock_get.await_args.kwargs['max_completion_tokens'] == 2048

    @pytest.mark.asyncio
    async def test_fallback_uses_small_completion_budget(self):
        from sentiment import score_messages
        msgs = [{'content': 'hello', 'author_role': 'User'}]
        mock_client = AsyncMock()
        with patch(
            'sentiment.get_response',
            new_callable=AsyncMock,
            side_effect=[Exception('batch failed'), '0.25'],
        ) as mock_get:
            result = await score_messages(mock_client, msgs)
        assert result[0]['sentiment_score'] == 0.25
        assert mock_get.await_args_list[1].kwargs['max_completion_tokens'] == 32

    @pytest.mark.asyncio
    async def test_filters_admin_role(self):
        from sentiment import score_messages
        msgs = [
            {'content': 'admin msg', 'author_role': 'Admin'},
        ]
        mock_client = AsyncMock()
        with patch('sentiment.get_response', new_callable=AsyncMock):
            result = await score_messages(mock_client, msgs)
        assert len(result) == 0

    @pytest.mark.asyncio
    async def test_filters_moderators_role(self):
        from sentiment import score_messages
        msgs = [
            {'content': 'mod msg', 'author_role': 'Moderators'},
        ]
        mock_client = AsyncMock()
        with patch('sentiment.get_response', new_callable=AsyncMock):
            result = await score_messages(mock_client, msgs)
        assert len(result) == 0


class TestFilterDesignMessages:
    """Tests for filter_design_messages helper."""

    @pytest.mark.asyncio
    async def test_filters_microsoft_roles_before_ai(self):
        from main import filter_design_messages
        msgs = [
            {'content': 'UI is broken', 'author_role': 'Microsoft'},
            {'content': 'navigation is confusing', 'author_role': 'User'},
        ]
        mock_client = AsyncMock()
        with patch('main.get_response', new_callable=AsyncMock, return_value='[{"content": "navigation is confusing", "author_role": "User"}]'):
            result = await filter_design_messages(mock_client, msgs)
        assert len(result) == 1
        assert result[0]['content'] == 'navigation is confusing'

    @pytest.mark.asyncio
    async def test_filters_admin_roles(self):
        from main import filter_design_messages
        msgs = [
            {'content': 'button misaligned', 'author_role': 'Admin'},
            {'content': 'form is hard to use', 'author_role': 'Member'},
        ]
        mock_client = AsyncMock()
        with patch('main.get_response', new_callable=AsyncMock, return_value='[{"content": "form is hard to use", "author_role": "Member"}]'):
            result = await filter_design_messages(mock_client, msgs)
        assert len(result) == 1
        assert result[0]['content'] == 'form is hard to use'

    @pytest.mark.asyncio
    async def test_empty_input(self):
        from main import filter_design_messages
        mock_client = AsyncMock()
        result = await filter_design_messages(mock_client, [])
        assert result == []

    @pytest.mark.asyncio
    async def test_all_filtered_roles(self):
        from main import filter_design_messages
        msgs = [
            {'content': 'msg1', 'author_role': 'Microsoft'},
            {'content': 'msg2', 'author_role': 'Admin'},
            {'content': 'msg3', 'author_role': 'Moderators'},
        ]
        mock_client = AsyncMock()
        result = await filter_design_messages(mock_client, msgs)
        assert result == []

    @pytest.mark.asyncio
    async def test_handles_batch_failure_gracefully(self):
        from main import filter_design_messages
        msgs = [{'content': f'msg{i}', 'author_role': 'User'} for i in range(30)]
        mock_client = AsyncMock()
        with patch('main.get_response', new_callable=AsyncMock, side_effect=[
            '[{"content": "msg0", "author_role": "User"}]',
            Exception("API error"),
        ]):
            result = await filter_design_messages(mock_client, msgs)
        assert len(result) == 1

    @pytest.mark.asyncio
    async def test_handles_markdown_fenced_response(self):
        from main import filter_design_messages
        msgs = [{'content': 'icons too small', 'author_role': 'User'}]
        mock_client = AsyncMock()
        with patch('main.get_response', new_callable=AsyncMock, return_value='```json\n[{"content": "icons too small", "author_role": "User"}]\n```'):
            result = await filter_design_messages(mock_client, msgs)
        assert len(result) == 1

    @pytest.mark.asyncio
    async def test_no_design_messages_returns_empty(self):
        from main import filter_design_messages
        msgs = [{'content': 'how do I deploy?', 'author_role': 'User'}]
        mock_client = AsyncMock()
        with patch('main.get_response', new_callable=AsyncMock, return_value='[]'):
            result = await filter_design_messages(mock_client, msgs)
        assert result == []


class TestBuildPulseReportRoleFilter:
    """Tests that build_pulse_report filters Microsoft/Admin/Moderator roles from Key Takeaways."""

    @pytest.mark.asyncio
    async def test_key_takeaways_excludes_filtered_roles(self):
        """Verify the prompt sent for key_takeaways contains only community messages."""
        from main import build_pulse_report
        from datetime import datetime, timezone
        import json

        mock_bot = AsyncMock()
        mock_bot.azure_client = AsyncMock()

        community_msg = {'channel': 'general', 'author': 'user1', 'content': 'love the new feature',
                         'link': 'http://link1', 'author_role': 'User'}
        microsoft_msg = {'channel': 'general', 'author': 'msft1', 'content': 'we shipped a fix',
                         'link': 'http://link2', 'author_role': 'Microsoft'}
        admin_msg = {'channel': 'general', 'author': 'admin1', 'content': 'pinned message',
                     'link': 'http://link3', 'author_role': 'Admin'}

        mock_channel = AsyncMock()
        mock_channel.name = 'general'

        mock_discord_msgs = []
        for m in [community_msg, microsoft_msg, admin_msg]:
            mock_msg = AsyncMock()
            mock_msg.author.name = m['author']
            mock_msg.content = m['content']
            mock_msg.jump_url = m['link']
            mock_msg.author.top_role = m['author_role']
            mock_discord_msgs.append(mock_msg)

        from unittest.mock import MagicMock
        mock_channel.history = MagicMock(return_value=AsyncIteratorMock(mock_discord_msgs))
        mock_bot.get_all_channels = MagicMock(return_value=[mock_channel])

        with patch('main.score_messages', new_callable=AsyncMock, return_value=[community_msg]) as mock_score, \
             patch('main.summarize_scores', return_value={
                 'positive_pct': 100.0, 'negative_pct': 0.0, 'neutral_pct': 0.0,
                 'average_score': 0.8, 'total': 1,
                 'top_positive_messages': [], 'top_negative_messages': []
             }), \
             patch('main.get_response', new_callable=AsyncMock, return_value='## Takeaways\n- Great feature') as mock_get:
            await build_pulse_report(mock_bot,
                                     datetime(2025, 1, 1, tzinfo=timezone.utc),
                                     datetime(2025, 1, 31, tzinfo=timezone.utc),
                                     ['general'])

            # First call is key_takeaways — verify it only got community messages
            takeaway_call = mock_get.call_args_list[0]
            prompt_data = json.loads(takeaway_call.kwargs.get('prompt', takeaway_call[1].get('prompt', '[]')))
            authors = [m['author'] for m in prompt_data]
            assert 'user1' in authors
            assert 'msft1' not in authors, "Microsoft role user should be filtered from Key Takeaways"
            assert 'admin1' not in authors, "Admin role user should be filtered from Key Takeaways"


class AsyncIteratorMock:
    """Helper to mock async iterators like channel.history()."""
    def __init__(self, items):
        self._items = items
        self._index = 0

    def __aiter__(self):
        self._index = 0
        return self

    async def __anext__(self):
        if self._index >= len(self._items):
            raise StopAsyncIteration
        item = self._items[self._index]
        self._index += 1
        return item
