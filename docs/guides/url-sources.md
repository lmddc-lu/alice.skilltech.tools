# How to add web pages to your Alice chatbot

Besides uploaded files and Moodle content, a chatbot can use web pages as knowledge sources: a single page, or a small section of a site by following its links. Alice fetches the pages when you add them and again on every synchronization, so the chatbot stays up to date when they change.

## How it works

Web pages live in your library, next to your files and Moodle connections. You add a page once and then link it to as many chatbots as you like.

Pages are fetched by a separate page fetcher ([Firecrawl](https://github.com/firecrawl/firecrawl)) that runs on its own server. It opens each page like a browser, so pages that build their content with JavaScript work too, and it keeps only the main content of the page: navigation menus, footers and cookie banners are left out.

During every knowledge base synchronization (manual, scheduled, or triggered by a content change), Alice fetches the linked pages again before indexing them alongside your other materials. A page whose text did not change is not indexed again. Answers based on a page cite it with a link back to the original address, marked with a globe icon so students can tell a web page from a course document.

If a page becomes unreachable, the chatbot keeps answering from the last copy that was fetched successfully, and the page shows why the latest fetch failed.

## Adding web pages to your library

1. Open **My Library** and select **URLs** in the left rail.
2. Paste one or more addresses, one per line. They must start with `https://`.
3. To add a small documentation section rather than one page, tick **Follow links on the same site** and choose the depth (1 or 2 link hops) and the maximum number of pages (up to 25).
4. Click **Add**.

Each address is checked on its own: a line that cannot be added (not https, already in your library, over the limit) stays in the box with the reason, while the other lines are added. The pages are fetched right away; after a few seconds each card shows the page title, how much text was extracted, and when it was fetched. Open **pages fetched** on a card to see every page with the start of its text, or why it could not be used.

When following links, Alice only visits pages of the same site that sit below the address you pasted (for `https://example.com/guide/`, pages under `/guide/`), and skips the pages the site's `robots.txt` excludes. Following links stops after 5 minutes; the pages fetched by then are kept.

## When a page cannot be used

A page that could not be fetched shows the reason on its card:

- **Unreachable**: the address does not resolve, the site did not answer, its certificate is invalid, or following its links took more than 5 minutes before any page was fetched.
- **Page not found**: the site answered 404.
- **Blocked or login required**: the site refused automated access, or the page sits behind a login. The fetcher cannot always tell these two apart.
- **No text could be extracted**: the page loaded but contains no readable text, for example a scanned PDF.
- **Page fetcher unavailable**: the fetcher itself could not be reached; try again later.

Fix the address or remove it. Content behind a login cannot be fetched; export it and upload it as a file instead.

## Fetching a page again

Pages are fetched again on every synchronization of the chatbots using them, including scheduled reindexes. To refresh a page now, click **Fetch again** on its card; chatbots using it pick up the new content on their next synchronization. Each card shows when the page was last fetched and when its content last changed.

## Linking web pages to a chatbot

1. Open the chatbot and find the **Content sources** section.
2. Click **Manage sources** and switch to the **URLs** tab.
3. Tick the pages this chatbot should use, or paste new addresses to add them to your library and select them in one step.
4. Click **Save changes**.

Saving re-indexes the chatbot's knowledge base, so the change takes a moment to become visible in answers.

## Checking what Alice extracted from a page

On the **URLs** row of the **Content sources** section, click **Browse content** to open a preview of the text indexed from each page during the last synchronization. A page added by following links opens as a folder of the pages it reached. This is the exact content the chatbot grounds its answers in, so it is the first place to look when answers based on a page seem incomplete.

## Deleting a web page

Delete a page from the **URLs** view of your library. A page still linked to a chatbot cannot be deleted; unlink it from those chatbots first. The chatbots using it are named in the error message and on the page's card. Deleting a page also removes its fetched copies.

## Limits and rules

- A chatbot can use up to **50** web pages and your library can hold up to **200**. A single page counts as 1; a page added with **Follow links on the same site** counts as its maximum number of pages.
- Following links goes at most **2** link hops deep and reaches at most **25** pages per address.
- Only `https://` addresses are accepted, and they must be publicly reachable. Addresses that resolve to private or internal networks are rejected, for every account.
- Pages are fetched anonymously, from the page fetcher's server.
