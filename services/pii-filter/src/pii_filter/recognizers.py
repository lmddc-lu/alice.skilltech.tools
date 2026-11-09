"""Presidio recognizers used by the detector.

Two kinds of recognizers run on every message:

- GLiNER (``urchade/gliner_multi_pii-v1``), a multilingual zero-shot NER model,
  for free-form PII: person names, street addresses, phone numbers and
  identity numbers. It is asked for the natural-language labels in
  ``GLINER_LABELS`` and each label is mapped to an entity type.
- Presidio pattern recognizers for structured PII: email, IBAN (checksum
  validated), credit card (Luhn validated), IP address, phone numbers
  (libphonenumber, see ``_MobileOrInternationalPhoneRecognizer``), plus a
  Luxembourg national identification number (matricule) pattern.

Cities, organisations and dates are deliberately not detected: on course
chatbots they are subject matter, and the redacted text is also the
retrieval query.

Presidio filters recognizers by language, but every recognizer here is
language-agnostic, so they are all registered under the single ``LANGUAGE``
code and messages in any language are analysed with it.
"""

import phonenumbers
from presidio_analyzer import (
    EntityRecognizer,
    Pattern,
    PatternRecognizer,
    RecognizerRegistry,
    RecognizerResult,
)
from presidio_analyzer.nlp_engine import NlpArtifacts
from presidio_analyzer.predefined_recognizers import (
    CreditCardRecognizer,
    EmailRecognizer,
    GLiNERRecognizer,
    IbanRecognizer,
    IpRecognizer,
    PhoneRecognizer,
)

# spaCy's code for "multi-language".
LANGUAGE = "xx"

# GLiNER label -> entity type reported by the service.
GLINER_LABELS: dict[str, str] = {
    "person": "PERSON",
    "street address": "STREET_ADDRESS",
    "phone number": "PHONE_NUMBER",
    "date of birth": "DATE_OF_BIRTH",
    "passport number": "PASSPORT_NUMBER",
    "identity card number": "ID_CARD_NUMBER",
    "social security number": "SOCIAL_SECURITY_NUMBER",
    "tax identification number": "TAX_ID",
    "bank account number": "BANK_ACCOUNT_NUMBER",
}

# Personal pronouns in French, German, Luxembourgish and English. GLiNER
# sometimes tags a lone pronoun ("Je", "ech") as PERSON; a detection whose
# whole text is one of these is dropped. Passed to the analyzer as a regex
# allow list, which Presidio matches case-insensitively with search(), hence
# the \A...\Z anchors.
PRONOUNS_ALLOW_LIST_REGEX = (
    r"\A(?:"
    # French
    r"je|j'|tu|il|elle|on|nous|vous|ils|elles|moi|toi|lui|eux|me|te|se"
    # German
    r"|ich|du|er|sie|es|wir|ihr|mich|dich|mir|dir|ihn|ihm|uns|euch|ihnen"
    # Luxembourgish
    r"|ech|hien|hatt|si|mech|dech|him|eis|iech|hinnen"
    # English
    r"|i|you|he|she|it|we|they|him|her|us|them"
    r")\Z"
)

# Luxembourg matricule: birth date YYYYMMDD, 3 digits, 2 check digits, with the
# optional spaces people type ("2009 0412 123 45").
_LU_NATIONAL_ID_REGEX = (
    r"\b(?:19|20)\d{2}\s?(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])\s?\d{3}\s?\d{2}\b"
)


class _OwnLabelsGLiNERRecognizer(GLiNERRecognizer):
    """GLiNER asked only for the labels in ``GLINER_LABELS``.

    The analyzer passes every registered entity type to every recognizer, and
    ``GLiNERRecognizer`` adds each unknown type as an extra model label, so
    GLiNER would also predict CREDIT_CARD, IBAN_CODE... and tag words like
    "Mastercard". Those types belong to the validated pattern recognizers."""

    def analyze(
        self,
        text: str,
        entities: list[str],
        nlp_artifacts: NlpArtifacts | None = None,
    ) -> list[RecognizerResult]:
        own = [e for e in entities if e in self.supported_entities]
        return super().analyze(text=text, entities=own, nlp_artifacts=nlp_artifacts)


# Regions whose national formats ("621 123 456", "06 12 34 56 78") are
# recognised; numbers written with a country code are recognised whatever
# their region.
PHONE_REGIONS = ("LU", "FR", "DE", "BE")

_MOBILE_TYPES = frozenset(
    {
        phonenumbers.PhoneNumberType.MOBILE,
        phonenumbers.PhoneNumberType.FIXED_LINE_OR_MOBILE,
    }
)


class _MobileOrInternationalPhoneRecognizer(PhoneRecognizer):
    """Phone numbers found by libphonenumber, kept only when they are mobile
    numbers or written with a country code ("+352 ...", "00352 ...").

    GLiNER scores national numbers without a context word below the
    threshold ("621 123 456" ~0.43). Luxembourg fixed lines are 4 to 11
    digits, so as a national number any year, order reference or IBAN group
    would match; those stay with GLiNER, which finds them next to a word
    like "tel".

    ``SCORE`` is above the API's 0.5 threshold: Presidio's default 0.4 relies
    on context-word boosting, which needs NLP artifacts the no-op engine
    does not produce."""

    SCORE = 0.6

    def analyze(
        self,
        text: str,
        entities: list[str],
        nlp_artifacts: NlpArtifacts | None = None,
    ) -> list[RecognizerResult]:
        results = [
            self._get_recognizer_result(match, text, region, nlp_artifacts)
            for region in self.supported_regions
            for match in phonenumbers.PhoneNumberMatcher(
                text, region, leniency=phonenumbers.Leniency.VALID
            )
            if match.raw_string.startswith(("+", "00"))
            or phonenumbers.number_type(match.number) in _MOBILE_TYPES
        ]
        return EntityRecognizer.remove_duplicates(results)


def build_registry(model_name: str, device: str) -> RecognizerRegistry:
    """Registry with the GLiNER model loaded on ``device`` and the pattern
    recognizers, all registered under ``LANGUAGE``."""
    registry = RecognizerRegistry(supported_languages=[LANGUAGE])
    registry.add_recognizer(
        _OwnLabelsGLiNERRecognizer(
            supported_language=LANGUAGE,
            entity_mapping=GLINER_LABELS,
            model_name=model_name,
            map_location=device,
        )
    )
    registry.add_recognizer(EmailRecognizer(supported_language=LANGUAGE))
    registry.add_recognizer(IbanRecognizer(supported_language=LANGUAGE))
    registry.add_recognizer(CreditCardRecognizer(supported_language=LANGUAGE))
    registry.add_recognizer(IpRecognizer(supported_language=LANGUAGE))
    registry.add_recognizer(
        _MobileOrInternationalPhoneRecognizer(
            supported_language=LANGUAGE, supported_regions=PHONE_REGIONS
        )
    )
    registry.add_recognizer(
        PatternRecognizer(
            supported_entity="LU_NATIONAL_ID",
            name="LuNationalIdRecognizer",
            supported_language=LANGUAGE,
            patterns=[Pattern("lu_matricule", _LU_NATIONAL_ID_REGEX, 0.6)],
        )
    )
    return registry
