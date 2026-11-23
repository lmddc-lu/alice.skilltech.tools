// Hostname without a leading "www.", so lmddc.lu and www.lmddc.lu match.
function siteOf(url: URL): string {
  return url.hostname.replace(/^www\./, '');
}

// Address of a crawled page as shown in a list: its path when it is on the
// entry's site (titles repeat across languages and PDFs often carry a
// wrong one), with the host in front when the crawl left that site.
export function pagePathLabel(entryUrl: string, pageUrl: string): string {
  const entry = new URL(entryUrl);
  const page = new URL(pageUrl);
  const path = decodeURIComponent(page.pathname + page.search);
  return siteOf(page) === siteOf(entry) ? path : `${page.hostname}${path}`;
}
