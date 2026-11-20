"""Sliding window over the conversation so the prompt fits the model's context.

The serving instance rejects any request above its context window with an
HTTP 400, which the client only sees as a generic stream error. Instead of
letting a long conversation fail forever, the oldest turns are dropped before
the LLM call while the system prompt and the current question always survive.
"""

from haystack.dataclasses import ChatMessage
from haystack.hooks.compaction import Compactor
from haystack.token_counters import TokenCounter
from loguru import logger


def prompt_token_budget(context_window: int, response_reserve_tokens: int) -> int:
    """Tokens available for the prompt once room for the response is reserved.

    :raises ValueError: when the reserve leaves no room for any prompt at all.
    """
    budget = context_window - response_reserve_tokens
    if budget <= 0:
        raise ValueError(
            "LLM_RESPONSE_RESERVE_TOKENS must be smaller than LLM_CONTEXT_WINDOW: "
            f"reserve={response_reserve_tokens}, window={context_window}"
        )
    return budget


def fit_messages_to_budget(
    messages: list[ChatMessage],
    budget_tokens: int,
    token_counter: TokenCounter,
    compactor: Compactor,
) -> list[ChatMessage]:
    """Return the messages windowed down to ``budget_tokens``.

    Returns the input list unchanged when it already fits or when nothing can
    be removed (only the protected system prompt and current question are left),
    in which case a warning is logged and the LLM call is left to fail loudly.
    """
    compacted = compactor.compact(
        messages, target_tokens=budget_tokens, token_counter=token_counter
    )
    if compacted is None:
        estimated = token_counter.count(messages)
        if estimated > budget_tokens:
            logger.warning(
                f"Prompt exceeds the context budget even without history: "
                f"estimated {estimated} tokens, budget {budget_tokens} tokens, "
                f"{len(messages)} messages"
            )
        return messages

    logger.warning(
        f"Conversation history windowed to fit the context: kept "
        f"{len(compacted)} of {len(messages)} messages, "
        f"estimated {token_counter.count(compacted)} tokens, budget {budget_tokens} tokens"
    )
    return compacted
