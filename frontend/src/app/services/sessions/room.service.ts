import { Injectable, inject } from '@angular/core';
import { HttpClient } from '@angular/common/http';
import { Observable } from 'rxjs';
import { environment } from '../../../environments/environment';
import {
  RoomEntryInfo,
  RoomEntryRequest,
  RoomMessageOut,
  RoomPublicInfo,
} from '../../interfaces/session-i';

// Student side of a supervised room. Students type an access code on the join
// page; entering sets an HttpOnly cookie named after the room, which is the
// student's identity from then on. There is no account.
@Injectable({
  providedIn: 'root',
})
export class RoomService {
  private http = inject(HttpClient);
  private baseUrl = `${environment.apiBaseUrl}/rooms`;

  entryInfo(accessCode: string): Observable<RoomEntryInfo> {
    return this.http.get<RoomEntryInfo>(`${this.baseUrl}/entry/${encodeURIComponent(accessCode)}`);
  }

  enter(body: RoomEntryRequest): Observable<RoomPublicInfo> {
    return this.http.post<RoomPublicInfo>(`${this.baseUrl}/entry`, body);
  }

  info(code: string): Observable<RoomPublicInfo> {
    return this.http.get<RoomPublicInfo>(`${this.baseUrl}/${code}`);
  }

  messages(code: string, afterSeq: number): Observable<RoomMessageOut[]> {
    return this.http.get<RoomMessageOut[]>(`${this.baseUrl}/${code}/messages`, {
      params: { after_seq: afterSeq },
    });
  }

  streamUrl(code: string): string {
    return `${this.baseUrl}/${code}/chat/stream`;
  }

  eventsUrl(code: string): string {
    return `${this.baseUrl}/${code}/events`;
  }

  previewUrl(code: string, fileId: string | null): string {
    if (!fileId) return '#';
    return `${this.baseUrl}/${code}/files/${fileId}/preview`;
  }
}
