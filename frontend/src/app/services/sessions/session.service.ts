import { Injectable, inject } from '@angular/core';
import { HttpClient } from '@angular/common/http';
import { Observable } from 'rxjs';
import { environment } from '../../../environments/environment';
import {
  RoomFlagOut,
  RoomMessageOut,
  RoomOut,
  SessionWelcome,
  SupervisedSessionCreate,
  SupervisedSessionDetail,
  SupervisedSessionSummary,
  TeacherMessageCreate,
} from '../../interfaces/session-i';

// Teacher side of supervised sessions (cookie-authenticated).
@Injectable({
  providedIn: 'root',
})
export class SessionService {
  private http = inject(HttpClient);
  private baseUrl = `${environment.apiBaseUrl}/supervised-sessions`;

  list(): Observable<SupervisedSessionSummary[]> {
    return this.http.get<SupervisedSessionSummary[]>(this.baseUrl);
  }

  create(body: SupervisedSessionCreate): Observable<SupervisedSessionDetail> {
    return this.http.post<SupervisedSessionDetail>(this.baseUrl, body);
  }

  get(id: string): Observable<SupervisedSessionDetail> {
    return this.http.get<SupervisedSessionDetail>(`${this.baseUrl}/${id}`);
  }

  end(id: string): Observable<SupervisedSessionDetail> {
    return this.http.post<SupervisedSessionDetail>(`${this.baseUrl}/${id}/end`, null);
  }

  pauseAll(id: string): Observable<SupervisedSessionDetail> {
    return this.http.post<SupervisedSessionDetail>(`${this.baseUrl}/${id}/rooms/pause`, null);
  }

  resumeAll(id: string): Observable<SupervisedSessionDetail> {
    return this.http.post<SupervisedSessionDetail>(`${this.baseUrl}/${id}/rooms/resume`, null);
  }

  updateWelcome(id: string, welcome: SessionWelcome): Observable<SupervisedSessionDetail> {
    return this.http.put<SupervisedSessionDetail>(`${this.baseUrl}/${id}/welcome`, welcome);
  }

  pauseRoom(id: string, roomId: string): Observable<RoomOut> {
    return this.http.post<RoomOut>(`${this.baseUrl}/${id}/rooms/${roomId}/pause`, null);
  }

  resumeRoom(id: string, roomId: string): Observable<RoomOut> {
    return this.http.post<RoomOut>(`${this.baseUrl}/${id}/rooms/${roomId}/resume`, null);
  }

  closeRoom(id: string, roomId: string): Observable<RoomOut> {
    return this.http.post<RoomOut>(`${this.baseUrl}/${id}/rooms/${roomId}/close`, null);
  }

  resetRoomAccess(id: string, roomId: string): Observable<RoomOut> {
    return this.http.post<RoomOut>(`${this.baseUrl}/${id}/rooms/${roomId}/reset-access`, null);
  }

  listRoomMessages(id: string, roomId: string, afterSeq: number): Observable<RoomMessageOut[]> {
    return this.http.get<RoomMessageOut[]>(`${this.baseUrl}/${id}/rooms/${roomId}/messages`, {
      params: { after_seq: afterSeq },
    });
  }

  sendTeacherMessage(id: string, roomId: string, body: TeacherMessageCreate): Observable<RoomMessageOut> {
    return this.http.post<RoomMessageOut>(`${this.baseUrl}/${id}/rooms/${roomId}/messages`, body);
  }

  listRoomFlags(id: string, roomId: string): Observable<RoomFlagOut[]> {
    return this.http.get<RoomFlagOut[]>(`${this.baseUrl}/${id}/rooms/${roomId}/flags`);
  }

  dismissFlag(id: string, roomId: string, flagId: string): Observable<RoomOut> {
    return this.http.post<RoomOut>(
      `${this.baseUrl}/${id}/rooms/${roomId}/flags/${flagId}/dismiss`,
      null
    );
  }

  eventsUrl(id: string): string {
    return `${this.baseUrl}/${id}/events`;
  }
}
