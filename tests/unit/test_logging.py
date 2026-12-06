from assetflow.platform.logging import redact_processor


def test_sensitive_keys_are_redacted_recursively() -> None:
    event = {
        "event": "login",
        "password": "hunter2",
        "headers": {"Authorization": "Bearer abc", "accept": "json"},
        "refresh_token": "t",
        "user": "kept",
    }
    result = redact_processor(None, "info", event)
    assert result["password"] == "[REDACTED]"
    assert result["refresh_token"] == "[REDACTED]"
    assert result["headers"] == {"Authorization": "[REDACTED]", "accept": "json"}
    assert result["user"] == "kept"
