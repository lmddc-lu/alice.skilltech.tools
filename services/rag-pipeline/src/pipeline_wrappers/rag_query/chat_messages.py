"""Split an OpenAI-style chat request into the question and its history, free
of hayhooks imports so the logic is unit-testable without the server stack."""


class NoUserMessageError(ValueError):
    pass


def split_question_and_history(
    messages: list[dict],
) -> tuple[str, list[dict[str, str]]]:
    """The last user message is the question; the user and assistant messages
    before it are the history.

    Messages after the last user message (for example a trailing assistant or
    system message) belong to neither, so the question never also appears in
    the history.

    :raises NoUserMessageError: when no message has the user role.
    """
    user_indexes = [i for i, msg in enumerate(messages) if msg.get("role") == "user"]
    if not user_indexes:
        roles = [msg.get("role") for msg in messages]
        raise NoUserMessageError(
            f"Chat request has no user message to answer; message roles: {roles}"
        )
    last_user_index = user_indexes[-1]

    question = messages[last_user_index].get("content", "")
    history = [
        {"role": msg["role"], "content": msg.get("content", "")}
        for msg in messages[:last_user_index]
        if msg.get("role") in ("user", "assistant")
    ]
    return question, history
