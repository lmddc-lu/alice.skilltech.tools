# How supervised sessions give teachers oversight of a chatbot used in class

A supervised session is a time-boxed run of one of your chatbots with a class. Instead of sharing an open link, you hand each student (or group) a **room**: their own conversation with the chatbot that you can watch live. Rooms need no student account.

![Session dashboard with four rooms, one of them flagged](../images/session-dashboard.png)
*The session dashboard: every room's state and latest message, with alerts and rooms still waiting listed on the left.*

## Running a session

1. In the dashboard, open **Sessions** and click **Start a session**.
2. Pick the chatbot students will talk to and name the session.
3. Choose how students are identified:
    - **I name the rooms**: one room per student or group, each with its own code.
    - **Students enter a nickname**: one code for the whole class, each student gets a free room.

    ![Rooms step of the session wizard with four named rooms](../images/session-create-rooms.png)

4. Check the opening question and prompt suggestions. By default the session uses the chatbot's; you can change them for this session only.
5. Pick a duration, or an end time with **Other**, then review the settings and click **Start the session**.
6. The **Student access** window lists the join link and, for each room, its code and QR code. Use **Printable list** for a hand-out or **Show full screen** to project it. **Invite** opens it again later.

    ![Student access window with a code and QR code per room](../images/session-student-access.png)

7. Follow the class from the session dashboard. Open a room to read its live transcript and send a message as the teacher.

    ![Room transcript with a message sent by the teacher](../images/session-room-transcript.png)

## What the teacher gets

- One join link and QR code per room, and a printable list to hand out.
- A live dashboard: who has joined, how many messages, last activity, and an alert when a message was flagged.
- The live transcript of any room, and the ability to send a message the student sees as coming from you.
- Pause or close a single room, pause all rooms, or end the session in one action.
- An automatic end: the session closes itself at the end time you set (at most 24 hours after creation).
- A short AI summary of each room once it closes, and a Markdown export of the whole session. Both state that the summaries are AI-generated and can contain errors.

## What the student sees

Opening the room link shows the session title, the room name (or a field for a nickname when the teacher left rooms open), a field for the access code when one is required, and a notice that the teacher can read the conversation while the session is open. The student then chats as usual. Teacher messages are marked as the teacher's. If a message contained personal data, the student gets a non-punitive notice and can keep working.

![Room entry page on a phone with the notice that the teacher can read the conversation](../images/session-student-join.png) ![Personal information prompt on a phone, offering to mask a name and an email](../images/session-student-pii.png)

*Left: the room entry page. Right: the student is asked whether to mask personal data before the message is sent.*

## Personal data

Every student message in a room goes through the [PII filter](pii-filter.md) before anything else sees it, whatever the chatbot's own filter setting. As in any chat with the filter on, the student is asked whether to mask what was detected or send it as is; IBANs, card numbers and national identification numbers are always masked. The transcript stores the message as the model received it: with `[TYPE_N]` placeholders where the student chose to mask, as typed where they chose to send it as is. A detection also creates a **flag** on the room, whatever the student chose: the category (personal data), a severity (low for names, medium for contact and location data, high for financial or identity numbers), and the entity types with the model's confidence. Flags never contain the detected text. The student still sees their own data in the chatbot's answer for the current message; the stored answer keeps the placeholders.

## Data lifecycle

| Data | Kept until |
|---|---|
| Room transcript (redacted) | The room closes and its summary is stored, at most a few minutes later. Transcripts are deleted even if the summary fails. |
| Flags (types and scores only) | Kept with the session record. |
| Room summaries | Kept with the session record. |
| Access codes | Kept with the session record, visible to the owner and admins only. |

Access codes are classroom codes, printed on the hand-out and short lived, so they are stored as typed rather than hashed. They are not user credentials.

## Rooms and devices

A room is bound to the first device that joins it. Reloading the page on that device rejoins the room silently; another device opening the same link is told the room is taken. **Reset device** on the dashboard detaches the current device so another one can join with the same link, which also works when a tablet was lost or replaced.

## How live updates work

The dashboard and the student page keep a server-sent events (SSE) connection open. The API fans changes out to all its workers through the shared valkey service (`EVENT_BUS_URL`), sends a heartbeat every 15 seconds to keep proxies from closing idle connections, and resends a full snapshot on every reconnect. Nothing is lost if valkey restarts: the browser reconnects and resyncs.

## Configuration

| Setting | Default | Meaning |
|---|---|---|
| `EVENT_BUS_URL` | `memory://` | Pub/sub for live updates; `valkey://valkey:6379/1` in docker. `memory://` only fits a single process. |
| `SUPERVISED_SESSION_MAX_HOURS` | 24 | Latest end time relative to creation. |
| `SUPERVISED_MAX_ROOMS_PER_SESSION` | 60 | Rooms per session. |
| `SUPERVISED_HISTORY_MAX_MESSAGES` | 40 | Transcript lines sent to the LLM per turn. |
| `SUPERVISED_SUMMARY_MAX_ATTEMPTS` | 3 | Summary attempts before the transcript is deleted without a summary. |
| `SUPERVISED_SSE_HEARTBEAT_SECONDS` | 15 | SSE heartbeat cadence. |
| `SUPERVISED_PRESENCE_TTL_SECONDS` | 45 | How long a student counts as connected after their last heartbeat. |

Summaries are generated by the rag-pipeline's `summarize` pipeline (`SUMMARIZE_*` settings in `services/rag-pipeline/src/imports/config.py`), in the language of the session, from the redacted transcript. Flag counts are appended from the stored flags, not asked of the model.
