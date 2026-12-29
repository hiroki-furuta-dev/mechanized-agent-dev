import json
import sys

from mechanized_agent_dev import agents, gitio, hooks, stop, translate

FAILURES = (*stop.FAILURES, gitio.GitError)


def refused(text: str) -> dict[str, str]:
    try:
        reason = hooks.refusal(text, agents.ANTIGRAVITY)
    except translate.InputError as error:
        reason = str(error)
    except FAILURES as error:
        reason = f"{agents.BROKEN_ENTRY}: {type(error).__name__}: {error}"
    return {} if reason is None else {"decision": "deny", "reason": reason}


def kept_going(text: str) -> dict[str, str]:
    if stop.reviewing():
        return {}
    again = False
    try:
        data = translate.read_table(text)
        again = data.get("continuationActive") is True
        found = stop.respond({"stop_hook_active": again}, translate.workplace(data)) or {}
    except (translate.InputError, *FAILURES) as error:
        found = stop.crashed(error, again)
    if found.get("decision") == "block":
        return {"decision": "continue", "reason": found["reason"]}
    if "systemMessage" in found:
        print(found["systemMessage"], file=sys.stderr)
    return {}


def run(event: str, text: str) -> int:
    answer = refused(text) if event == "pre" else kept_going(text) if event == "stop" else {}
    print(json.dumps(answer, ensure_ascii=False))
    return 0
