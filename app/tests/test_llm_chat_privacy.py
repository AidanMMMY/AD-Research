"""Private histories must never touch the old cross-conversation Redis cache."""

from unittest.mock import Mock, patch

from app.services.llm.llm_service import LLMService


def test_identical_followups_do_not_share_history_or_read_legacy_cache():
    provider = Mock()
    provider.chat.side_effect = ["first reply", "second reply"]
    service = LLMService(provider)
    with (
        patch("app.services.llm.llm_service.cache_get", return_value="legacy") as read,
        patch("app.services.llm.llm_service.cache_set") as write,
    ):
        for history, expected in [("A", "first reply"), ("B", "second reply")]:
            messages = [
                {"role": "assistant", "content": history},
                {"role": "user", "content": "继续"},
            ]
            assert service.chat_with_cache(messages) == expected
            assert provider.chat.call_args.kwargs["messages"] == messages
        read.assert_not_called()
        write.assert_not_called()
