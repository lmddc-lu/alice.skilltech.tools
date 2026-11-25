from uuid import uuid4

import pytest
from fastapi import HTTPException

from app.models.enums import ChatbotAccessLevel, ChatbotPersonaType
from app.models.tables import Chatbot, User
from app.services.access_service import (
    BCRYPT_MAX_PASSWORD_BYTES,
    CHATBOT_PASSWORD_REQUIRED,
    AccessService,
)

# Both entry points apply the same access rules to non-owners
ACCESS_CHECKS = (AccessService.verify_access, AccessService.check_can_chat)


def _asks_for_password(exc: HTTPException) -> bool:
    """Whether the chat page would open its password dialog for this refusal."""
    return (
        exc.status_code == 403
        and isinstance(exc.detail, dict)
        and exc.detail.get("code") == CHATBOT_PASSWORD_REQUIRED
    )


def _chatbot(
    owner: User, access_level: ChatbotAccessLevel, password_hash: str | None
) -> Chatbot:
    return Chatbot(
        name="Histoire",
        knowledge_base_id=uuid4(),
        owner_id=owner.id,
        persona_type=ChatbotPersonaType.ASSISTANT,
        access_level=access_level,
        password_hash=password_hash,
    )


class TestAccessServicePassword:
    def test_hash_then_verify_roundtrip(self) -> None:
        hashed = AccessService.hash_password("hunter2")

        assert hashed != "hunter2"
        assert hashed.startswith("$2")
        assert AccessService.verify_password("hunter2", hashed) is True
        assert AccessService.verify_password("wrong", hashed) is False

    def test_verify_legacy_passlib_hash(self) -> None:
        # Pinned $2b$ hash from passlib 1.7.4 (pre bcrypt-direct rewrite).
        # Guards against algorithm/format drift that would invalidate
        # every existing chatbot password in the DB.
        legacy_hash = "$2b$12$dKoNlyn/olYUzYC8T5gB4eBrLlhK8S5yizzynQl6tCYnKLaLRNUSC"

        assert (
            AccessService.verify_password("correct-horse-battery-staple", legacy_hash)
            is True
        )
        assert AccessService.verify_password("nope", legacy_hash) is False

    def test_hash_password_rejects_oversize(self) -> None:
        oversize = "a" * (BCRYPT_MAX_PASSWORD_BYTES + 1)

        with pytest.raises(HTTPException) as exc_info:
            AccessService.hash_password(oversize)

        assert exc_info.value.status_code == 400

    def test_hash_password_accepts_exactly_the_byte_limit(self) -> None:
        at_limit = "a" * BCRYPT_MAX_PASSWORD_BYTES

        hashed = AccessService.hash_password(at_limit)

        assert AccessService.verify_password(at_limit, hashed) is True

    def test_verify_password_oversize_returns_false(self) -> None:
        # oversize candidate must not crash bcrypt, just fails to match
        hashed = AccessService.hash_password("hunter2")
        oversize = "a" * (BCRYPT_MAX_PASSWORD_BYTES + 1)

        assert AccessService.verify_password(oversize, hashed) is False

    def test_verify_password_handles_malformed_hash(self) -> None:
        assert AccessService.verify_password("hunter2", "not-a-bcrypt-hash") is False


class TestAccessServicePrivate:
    def test_asks_anonymous_users_to_log_in_and_refuses_visitors(self) -> None:
        owner = User(id=uuid4(), email="owner@example.com")
        visitor = User(id=uuid4(), email="visitor@example.com")
        chatbot = _chatbot(owner, ChatbotAccessLevel.PRIVATE, None)

        for check in ACCESS_CHECKS:
            check(chatbot, owner, None)
            with pytest.raises(HTTPException) as anonymous:
                check(chatbot, None, None)
            # the chat page opens its login dialog on 401
            assert anonymous.value.status_code == 401
            with pytest.raises(HTTPException) as refused:
                check(chatbot, visitor, None)
            assert refused.value.status_code == 403
            assert not _asks_for_password(refused.value)


class TestAccessServicePasswordProtected:
    def test_right_password_opens_the_chatbot_to_anyone(self) -> None:
        owner = User(id=uuid4(), email="owner@example.com")
        visitor = User(id=uuid4(), email="visitor@example.com")
        hashed = AccessService.hash_password("hunter2")
        chatbot = _chatbot(owner, ChatbotAccessLevel.PASSWORD, hashed)

        for check in ACCESS_CHECKS:
            for user in (visitor, None):
                check(chatbot, user, "hunter2")

    def test_missing_or_wrong_password_asks_for_the_password(self) -> None:
        owner = User(id=uuid4(), email="owner@example.com")
        visitor = User(id=uuid4(), email="visitor@example.com")
        hashed = AccessService.hash_password("hunter2")
        chatbot = _chatbot(owner, ChatbotAccessLevel.PASSWORD, hashed)

        for check in ACCESS_CHECKS:
            for password in (None, "wrong"):
                with pytest.raises(HTTPException) as exc_info:
                    check(chatbot, visitor, password)
                assert _asks_for_password(exc_info.value)


class TestAccessServiceCanChat:
    def test_disabled_chatbot_answers_only_its_owner(self) -> None:
        owner = User(id=uuid4(), email="owner@example.com")
        visitor = User(id=uuid4(), email="visitor@example.com")
        chatbot = Chatbot(
            name="Histoire",
            knowledge_base_id=uuid4(),
            owner_id=owner.id,
            persona_type=ChatbotPersonaType.ASSISTANT,
            access_level=ChatbotAccessLevel.PUBLIC,
            enabled=False,
        )

        AccessService.check_can_chat(chatbot, owner, None)
        for user in (visitor, None):
            with pytest.raises(HTTPException) as exc_info:
                AccessService.check_can_chat(chatbot, user, None)
            assert exc_info.value.status_code == 403


class TestAccessServicePasswordWithoutHash:
    def test_both_checks_deny_everyone_but_the_owner(self) -> None:
        owner = User(id=uuid4(), email="owner@example.com")
        visitor = User(id=uuid4(), email="visitor@example.com")
        chatbot = Chatbot(
            name="Histoire",
            knowledge_base_id=uuid4(),
            owner_id=owner.id,
            persona_type=ChatbotPersonaType.ASSISTANT,
            access_level=ChatbotAccessLevel.PASSWORD,
            password_hash=None,
        )

        AccessService.verify_access(chatbot, owner, None)
        AccessService.check_can_chat(chatbot, owner, None)
        for check in (AccessService.verify_access, AccessService.check_can_chat):
            for user, password in ((visitor, "guess"), (None, None)):
                with pytest.raises(HTTPException) as exc_info:
                    check(chatbot, user, password)
                assert exc_info.value.status_code == 403
                # no password can open it, so the chat page must not ask for one
                assert not _asks_for_password(exc_info.value)
