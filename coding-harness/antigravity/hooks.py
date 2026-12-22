from typing import Any

from atowm_harness.hook import run


def event(data: dict[str, Any]) -> tuple[str, str, str] | None:
    session = data["conversationId"]
    if data.get("rootConversationId") not in (None, "", session):
        return None
    if data["hookEventName"] == "PreInvocation":
        return session, "start", data.get("lastUserInput", "")
    if data["hookEventName"] != "Stop":
        return None
    reason = data.get("terminationReason", "")
    if reason == "USER_CANCELED":
        return session, "stopped", ""
    if data.get("error") or reason == "ERROR" or reason.startswith("MAX_"):
        return session, "failed", ""
    if data.get("fullyIdle", True):
        return session, "complete", ""
    return None


if __name__ == "__main__":
    run(event)
