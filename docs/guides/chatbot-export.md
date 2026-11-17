# How to export and import an Alice chatbot

A chatbot can be exported to a zip archive and imported again as a new chatbot, by you or by a colleague, on the same Alice instance or on another one. The archive also keeps the chatbot's work readable without Alice: its settings, its files and the content of its Moodle courses.

## Exporting a chatbot

1. Open the chatbot and go to its **Settings**.
2. At the bottom, in the **Export** section, click **Export chatbot**.
3. The archive is built in the background. The section shows its progress, and you can leave the page and come back.
4. When it is ready, click **Download archive**.

Only the owner of a chatbot can export it. An archive stays available for 24 hours, after which you can export the chatbot again.

## What the archive contains

- `README.md`: what the archive is, what is in it and what was left out.
- `chatbot/settings.md`: the chatbot's settings in readable form, including its full persona prompt, and its avatar and header logo when it has them.
- `files/`: the library files the chatbot uses, as they were uploaded. Text entries are `.txt` files.
- `moodle/<course name>/`: the content of each linked Moodle course: section, activity and glossary text as HTML pages, and the files attached to activities. SCORM, H5P and cmi5 packages are kept as they are.
- `moodle/<course name>/not-imported/`: course files Alice does not accept in a library, such as videos, plain zip files or files over 100 MiB. They stay in the archive for reading but are not imported.
- `manifest.json`: the description Alice reads to import the archive.

Web pages are exported as their address and crawl settings only. They are fetched again when the archive is imported.

The archive never contains passwords, API tokens, Moodle tokens, conversations, usage counts or search indexes. Links and images inside the course pages still point to the Moodle site they come from.

## Moodle courses must have synced first

Moodle content is exported from the copy Alice keeps of each course, without contacting Moodle. A course that has never synced has no copy yet, so the export is refused and the course is named, with what to do:

- **has never synced**: reindex the chatbot, then export it again. When the last sync failed because Moodle refused the token, fix the Moodle token or unlink the course.
- **is no longer in Moodle**: unlink the course from the chatbot's sources.

A course whose latest sync failed but synced successfully before is exported from that older copy. The README shows the date of each course's copy.

## Size of the archive

Any chatbot can be exported, whatever its size. An import is limited to archives of **100 MiB**, the same limit on every Alice instance. When an archive is larger, the export section says so: you can still keep it outside Alice, but to share the chatbot, reduce its sources (for example course videos) and export it again.

## Importing an archive

1. On the dashboard, click **Create New Chatbot**.
2. On the first step, click **Import from archive**.
3. Click **Choose archive**, pick the zip file, then click **Import**.

The archive is checked completely before anything is created. If any part of it cannot be used, nothing is imported and every problem is listed: for example a file type this instance does not accept, or a web page address it refuses. The sender can then remove those sources and export again.

When the import succeeds, a report lists what was created, and **Open chatbot** opens the new chatbot. It starts indexing right away; until indexing ends, it cannot answer yet.

## What the import creates

- A new **private** chatbot owned by you, with the settings and branding of the archive. API access is off and the chatbot gets a new token.
- The archive's files, in your library. Moodle content becomes plain library files named `<course name> - <item name>`, cited and previewable like any upload. It is a snapshot: it is not linked to Moodle and does not update.
- The archive's web pages, in your library, fetched again during indexing.
- The automatic update schedule, when the chatbot has web pages. Its time is read in this instance's time zone; the report says when the archive came from another time zone.

## Importing into the same library again

Importing the same archive twice gives a second chatbot but does not copy files twice:

- A file whose content is already in your library is reused. If either copy is **knowledge only**, the reused file becomes knowledge only, in every chatbot of yours that uses it. The report lists those files.
- A web page already in your library is reused with your crawl settings, not the archive's. The report lists pages whose settings differ.

Nothing else in your library is changed.

## Things to know

- Files marked **knowledge only** are included in the archive with their flag. Anyone who has the zip can read them.
- An Alice update stops exports that are running at that moment. Export the chatbot again.
