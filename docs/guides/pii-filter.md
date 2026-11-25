# How the Personally Identifiable Information filter protects personal data in chats

> **Beta** This feature is new and still being refined. Detection is good but
> not perfect, treat it as a strong safeguard, not a guarantee.

The Personally Identifiable Information (PII) filter is a per-chatbot toggle that checks a
user's message for personal data **before it is sent to the large language model**
and lets the user decide whether to mask it. Masked data is replaced before the
model sees it, then restored in the answer shown back to the user, so the user
still reads a natural reply with their own details intact.

## What it does

When a user writes something like:

> Hi, my name is Marie Dupont, my email is marie@example.lu

the message is not sent straight away. The detected words ("Marie Dupont",
"marie@example.lu") are highlighted in the message, which offers three choices:

- **Mask and send**: the model receives
  > Hi, my name is [PERSON_1], my email is [EMAIL_ADDRESS_1]
- **Send as is**: the model receives the message as typed.
- **Edit**: the message goes back into the input box.

![Message with a highlighted name and email, and the Edit, Send as is and Mask and send buttons](../images/pii-filter-prompt.png)

After **Mask and send**, the user's message shows what the model received, with
the placeholders in place of the masked words.

![Sent message showing the PERSON_1 and EMAIL_ADDRESS_1 placeholders, followed by the answer](../images/pii-filter-masked.png)

IBANs, credit card numbers and Luxembourg national identification numbers are
always masked, whatever the user chooses, and are never asked about. A message
that only contains those is sent without asking.

If the model's answer echoes one of these placeholders, the filter swaps the
original value back in, so the user sees their real name and email and not the
placeholder.

When personal data is masked without the user being asked (IBANs, credit card
numbers, national identification numbers), the user is shown a warning so they
know it happened:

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
3. That's it - new messages to this chatbot are filtered from then on.

## Good to know

- Filtering adds a short delay per message (typically under a second) while the message is scanned.
- The choice applies to that message for the rest of the conversation: a message sent as is stays unmasked on later turns.
- Over the API (`/api/v1/chat/completions`) there is no one to ask, so everything detected is masked.
- In a [supervised session](supervised-sessions.md), every student message is filtered whatever the chatbot's setting, and the teacher is told when personal data was detected.
- Detection can occasionally miss an unusual name or, more rarely, flag a common word.
- Names of well-known people ("Victor Hugo") are detected like any other name, because the filter cannot tell a public figure from a classmate; choose **Send as is** to keep them in the question.
- The user's data is restored only when the model repeats the placeholder exactly. If the model paraphrases ("your last name"), there is nothing to restore, which is expected.
