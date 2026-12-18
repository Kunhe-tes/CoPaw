# -*- coding: utf-8 -*-
from swe.observability import token_distribution


def test_count_estimates_utf8_bytes():
    assert token_distribution.tokens_from_bytes(len("abcdefgh".encode())) == 2
    assert token_distribution.tokens_from_bytes(len("中文测试".encode())) == 3
    payload = {
        "messages": [{"role": "user", "content": "a"} for _ in range(100)],
    }
    assert (
        token_distribution.tokens_from_bytes(
            token_distribution.count_bytes([payload])["user"],
        )
        == 27
    )


def test_classification_separates_tool_calls_results_and_media():
    payload = {
        "kwargs": {
            "messages": [
                {"role": "system", "content": "sys"},
                {"role": "developer", "content": "dev"},
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": "hi"},
                        {"type": "image_url", "image_url": {"url": "secret"}},
                    ],
                },
                {
                    "role": "assistant",
                    "content": "hello",
                    "tool_calls": [{"name": "search"}],
                },
                {"role": "tool", "content": "result"},
                {"role": "other", "content": "extra"},
            ],
            "tools": [{"name": "search"}],
        },
    }
    result = token_distribution.count_bytes([payload, payload])
    assert result["system"] == 6
    assert result["developer"] == 6
    assert result["user"] == 4
    assert result["assistant"] == 10
    assert result["tool_result"] == 12
    assert result["other"] == 10
    assert result["tool_call"] > 0 and result["tool_description"] > 0
    assert "secret" not in str(token_distribution.classify(payload))


def test_structured_tool_results_and_reasoning_are_counted_without_media():
    payload = {
        "messages": [
            {
                "role": "tool",
                "content": {
                    "summary": "kept",
                    "count": 2,
                    "image_url": "secret",
                    "attachment": {
                        "type": "base64",
                        "media_type": "image/png",
                        "data": "secret",
                    },
                },
            },
            {
                "role": "assistant",
                "reasoning_content": "reason",
                "content": [{"type": "thinking", "thinking": "thought"}],
            },
        ],
    }
    result = token_distribution.classify(payload)
    assert '"summary":"kept"' in result["tool_result"][0]
    assert "secret" not in str(result)
    assert result["assistant"] == ["thought", "reason"]
