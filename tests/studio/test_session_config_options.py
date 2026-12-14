from acp.schema import ConfigOptionUpdate, NewSessionResponse

from hiraku.agents.session import _serialize_config_options


def test_sdk_session_options_keep_grouped_config_options_on_wire() -> None:
    response = NewSessionResponse.model_validate(
        {
            "sessionId": "session-1",
            "configOptions": [
                {
                    "id": "model",
                    "name": "Model",
                    "category": "model",
                    "type": "select",
                    "currentValue": "provider/model-a",
                    "options": [
                        {
                            "group": "provider",
                            "name": "Provider",
                            "options": [
                                {"value": "provider/model-a", "name": "Model A"}
                            ],
                        }
                    ],
                },
                {
                    "id": "effort",
                    "name": "Effort",
                    "category": "thought_level",
                    "type": "select",
                    "currentValue": "high",
                    "options": [{"value": "high", "name": "High"}],
                },
                {
                    "id": "mode",
                    "name": "Mode",
                    "category": "mode",
                    "type": "select",
                    "currentValue": "plan",
                    "options": [{"value": "plan", "name": "Plan"}],
                },
            ],
        }
    )

    serialized = _serialize_config_options(response.config_options or [])

    assert serialized[0]["currentValue"] == "provider/model-a"
    assert serialized[0]["options"][0]["group"] == "provider"
    assert serialized[1]["category"] == "thought_level"
    assert serialized[2]["category"] == "mode"


def test_sdk_deserializes_config_option_update_notification() -> None:
    update = ConfigOptionUpdate.model_validate(
        {
            "sessionUpdate": "config_option_update",
            "configOptions": [
                {
                    "id": "model",
                    "name": "Model",
                    "category": "model",
                    "type": "select",
                    "currentValue": "provider/model-b",
                    "options": [{"value": "provider/model-b", "name": "Model B"}],
                }
            ],
        }
    )

    assert update.session_update == "config_option_update"
    assert _serialize_config_options(update.config_options)[0]["currentValue"] == (
        "provider/model-b"
    )
