# How the Personally Identifiable Information filter protects personal data in chats

> **Beta** This feature is new and still being refined. Detection is good but
> not perfect treat it as a strong safeguard, not a guarantee.

The Personally Identifiable Information (PII) filter is a per-chatbot toggle that checks a
user's message for personal data **before it is sent to the large language model**
and lets the user decide whether to mask it. Masked data is replaced before the
model sees it, then restored in the answer shown back to the user, so the user
still reads a natural reply with their own details intact.

## What it does

When a user writes something like:

> Hi, my name is Marie Dupont, my email is marie@example.lu

the filter detects the personal data and the model actually receives:

> Hi, my name is [FIRSTNAME_1] [LASTNAME_1], my email is [EMAIL_1]

If the model's answer echoes one of these placeholders, the filter swaps the
original value back in, so the user sees their real name and email and not the
placeholder.

When personal data is detected and removed from a message, the user is also
shown a warning so they know it happened:

> Personal data was detected and removed from your message before it reached the
> AI. As a precaution, please avoid sharing personal information in this chat.

It detects names, email addresses, phone numbers, street addresses, dates of
birth, IBANs, credit cards, Luxembourg national identification numbers,
passport and ID card numbers and similar identifiers, in English, French,
German and other languages. Cities, organisations and dates other than a date
of birth are not removed, so questions about places or companies keep their
subject.

Detection runs as a separate service built on [Presidio](https://presidio.dataprivacystack.org/).
Names, addresses, phone numbers and identity numbers are found by a
multilingual machine-learning model (GLiNER); email addresses, IBANs and credit
card numbers are found by patterns, and IBANs and credit card numbers are only
removed when their check digits are valid.

## How to enable it

1. Open the chatbot you want to protect and go to the **Settings** tab.
2. Find **Personally Identifiable Information (PII) Filter** and toggle it on.
3. That's it new messages to this chatbot are filtered from then on.

## Good to know

- Filtering adds a short delay per message (typically under a second) while the message is scanned.
- The choice applies to that message for the rest of the conversation: a message sent as is stays unmasked on later turns.
- Over the API (`/api/v1/chat/completions`) there is no one to ask, so everything detected is masked.
- In a [supervised session](supervised-sessions.md), every student message is filtered whatever the chatbot's setting, and the teacher is told when personal data was detected.
- Detection can occasionally miss an unusual name or, more rarely, flag a common word.
- Names of well-known people ("Victor Hugo") are detected like any other name, because the filter cannot tell a public figure from a classmate; choose **Send as is** to keep them in the question.
- The user's data is restored only when the model repeats the placeholder exactly. If the model paraphrases ("your last name"), there is nothing to restore, which is expected.
