from typing import Any

from atowm_harness.hook import run


def event(data: dict[str, Any]) -> tuple[str, str, str] | None:
    if data.get("agent_id"):
        return None
    state = {
        "UserPromptSubmit": "start",
        "PermissionRequest": "waiting",
        "PostToolBatch": "working",
        "Stop": "complete",
        "StopFailure": "failed",
        "Interrupt": "stopped",
    }[data["hook_event_name"]]
    return data["session_id"], state, data.get("prompt", "")


if __name__ == "__main__":
    run(event)
