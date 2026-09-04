import { Injectable, inject } from '@angular/core';
import { HttpClient } from '@angular/common/http';
import { EMPTY, Observable, expand, switchMap, timer } from 'rxjs';
import {
  LibraryCoursesResponse,
  LibraryFile,
  LibraryFilesResponse,
  LibraryTextEntryUpdateResponse,
  LibraryUploadResponse,
  LibraryUrlPageContent,
  LibraryUrlsCreateResponse,
  LibraryUrlsResponse,
  LinkedChatbotsSync,
  MoodleConnection,
  MoodleConnectionCreateResponse,
  MoodleConnectionsResponse,
} from '../../interfaces/library-i';
import { TextEntryContentResponse } from '../../interfaces/chatbot-i';
import { environment } from '../../../environments/environment';

// how often the library is listed again while a web page is being fetched
const URL_FETCH_POLL_MS = 3000;
// how often the connections are listed again while one is synchronizing
const MOODLE_SYNC_POLL_MS = 3000;

@Injectable({
  providedIn: 'root',
})
export class LibraryService {
  private http = inject(HttpClient);
  private baseUrl = `${environment.apiBaseUrl}/library`;

  listFiles(): Observable<LibraryFilesResponse> {
    return this.http.get<LibraryFilesResponse>(`${this.baseUrl}/files`);
  }

  uploadFiles(files: File[]): Observable<LibraryUploadResponse> {
    const formData = new FormData();
    files.forEach((file) => {
      formData.append('files', file);
    });
    return this.http.post<LibraryUploadResponse>(
      `${this.baseUrl}/files`,
      formData
    );
  }

  createTextEntry(title: string, content: string): Observable<LibraryFile> {
    return this.http.post<LibraryFile>(`${this.baseUrl}/text-entries`, {
      title,
      content,
    });
  }

  updateTextEntry(
    fileId: string,
    title: string,
    content: string
  ): Observable<LibraryTextEntryUpdateResponse> {
    return this.http.put<LibraryTextEntryUpdateResponse>(
      `${this.baseUrl}/text-entries/${fileId}`,
      { title, content }
    );
  }

  setKnowledgeOnly(fileId: string, knowledgeOnly: boolean): Observable<LibraryFile> {
    return this.http.put<LibraryFile>(
      `${this.baseUrl}/files/${fileId}/knowledge-only`,
      { knowledge_only: knowledgeOnly }
    );
  }

  renameFile(fileId: string, name: string): Observable<LibraryFile> {
    return this.http.put<LibraryFile>(`${this.baseUrl}/files/${fileId}/name`, { name });
  }

  deleteFile(fileId: string): Observable<{ message: string; file_id: string }> {
    return this.http.delete<{ message: string; file_id: string }>(
      `${this.baseUrl}/files/${fileId}`
    );
  }

  getFileDownloadPath(fileId: string): string {
    return `${this.baseUrl}/files/${fileId}/download`;
  }

  getTextEntry(fileId: string): Observable<TextEntryContentResponse> {
    return this.http.get<TextEntryContentResponse>(
      `${this.baseUrl}/files/${fileId}/text`
    );
  }

  listUrls(): Observable<LibraryUrlsResponse> {
    return this.http.get<LibraryUrlsResponse>(`${this.baseUrl}/urls`);
  }

  // Lists the web pages, then lists them again every few seconds while one
  // of them is being fetched, and completes once none is.
  watchUrls(): Observable<LibraryUrlsResponse> {
    return this.listUrls().pipe(
      expand((response) =>
        response.urls.some((entry) => entry.fetch_status === 'fetching')
          ? timer(URL_FETCH_POLL_MS).pipe(switchMap(() => this.listUrls()))
          : EMPTY
      )
    );
  }

  addUrls(
    urls: string[],
    crawlDepth: number,
    maxPages: number
  ): Observable<LibraryUrlsCreateResponse> {
    return this.http.post<LibraryUrlsCreateResponse>(`${this.baseUrl}/urls`, {
      urls,
      crawl_depth: crawlDepth,
      max_pages: maxPages,
    });
  }

  // fetches the page again and syncs every chatbot using it
  refetchUrl(urlId: string): Observable<LinkedChatbotsSync> {
    return this.http.post<LinkedChatbotsSync>(
      `${this.baseUrl}/urls/${urlId}/refetch`,
      {}
    );
  }

  // changes the crawl depth and page cap, then fetches the page again and
  // syncs every chatbot using it
  updateUrlCrawl(
    urlId: string,
    crawlDepth: number,
    maxPages: number
  ): Observable<LinkedChatbotsSync> {
    return this.http.patch<LinkedChatbotsSync>(`${this.baseUrl}/urls/${urlId}`, {
      crawl_depth: crawlDepth,
      max_pages: maxPages,
    });
  }

  getUrlPageContent(
    urlId: string,
    pageId: string
  ): Observable<LibraryUrlPageContent> {
    return this.http.get<LibraryUrlPageContent>(
      `${this.baseUrl}/urls/${urlId}/pages/${pageId}/content`
    );
  }

  deleteUrl(urlId: string): Observable<{ message: string; url_id: string }> {
    return this.http.delete<{ message: string; url_id: string }>(
      `${this.baseUrl}/urls/${urlId}`
    );
  }

  listMoodleConnections(): Observable<MoodleConnectionsResponse> {
    return this.http.get<MoodleConnectionsResponse>(`${this.baseUrl}/moodle`);
  }

  // Lists the Moodle connections, then lists them again every few seconds
  // while one of them is synchronizing, and completes once none is.
  watchMoodleConnections(): Observable<MoodleConnectionsResponse> {
    return this.listMoodleConnections().pipe(
      expand((response) =>
        response.connections.some(
          (connection) => connection.sync_status === 'processing'
        )
          ? timer(MOODLE_SYNC_POLL_MS).pipe(
              switchMap(() => this.listMoodleConnections())
            )
          : EMPTY
      )
    );
  }

  createMoodleConnection(
    name: string,
    moodleUrl: string,
    token: string
  ): Observable<MoodleConnectionCreateResponse> {
    return this.http.post<MoodleConnectionCreateResponse>(
      `${this.baseUrl}/moodle`,
      { name, moodle_url: moodleUrl, token }
    );
  }

  updateMoodleConnection(
    connectionId: string,
    changes: { name?: string; token?: string }
  ): Observable<MoodleConnection> {
    return this.http.patch<MoodleConnection>(
      `${this.baseUrl}/moodle/${connectionId}`,
      changes
    );
  }

  // refreshes the connection and syncs every chatbot using it
  syncMoodleConnection(connectionId: string): Observable<LinkedChatbotsSync> {
    return this.http.post<LinkedChatbotsSync>(
      `${this.baseUrl}/moodle/${connectionId}/sync`,
      {}
    );
  }

  getMoodleCourses(connectionId: string): Observable<LibraryCoursesResponse> {
    return this.http.get<LibraryCoursesResponse>(
      `${this.baseUrl}/moodle/${connectionId}/courses`
    );
  }

  refreshMoodleCourses(
    connectionId: string
  ): Observable<LibraryCoursesResponse> {
    return this.http.post<LibraryCoursesResponse>(
      `${this.baseUrl}/moodle/${connectionId}/courses/refresh`,
      {}
    );
  }

  deleteMoodleConnection(
    connectionId: string
  ): Observable<{ message: string; datasource_id: string }> {
    return this.http.delete<{ message: string; datasource_id: string }>(
      `${this.baseUrl}/moodle/${connectionId}`
    );
  }
}
