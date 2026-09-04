import { Injectable, inject } from '@angular/core';
import { HttpClient } from '@angular/common/http';
import { Observable } from 'rxjs';
import {
  MoodleCoursesData,
  MoodleCourseStructure,
  FileParsedContent,
} from '../../interfaces/chatbot-i';

@Injectable({
  providedIn: 'root',
})
export class MoodleCoursesService {
  private http = inject(HttpClient);

  getMoodleCourses(chatbotId: string): Observable<MoodleCoursesData> {

    return this.http.get<MoodleCoursesData>(
      `/api/v2/chatbots/${chatbotId}/moodle-courses`
    );
  }

  getCourseStructure(
    chatbotId: string,
    courseId: string
  ): Observable<MoodleCourseStructure> {
    return this.http.get<MoodleCourseStructure>(
      `/api/v2/chatbots/${chatbotId}/moodle-courses/${courseId}/structure`
    );
  }

  getMoodleParsedContent(
    chatbotId: string,
    courseId: string,
    opts: { activityId?: string; fileId?: string; sectionId?: string; entryId?: string }
  ): Observable<FileParsedContent> {
    const params: Record<string, string> = {};
    if (opts.activityId) params['activity_id'] = opts.activityId;
    if (opts.fileId) params['file_id'] = opts.fileId;
    if (opts.sectionId) params['section_id'] = opts.sectionId;
    if (opts.entryId) params['entry_id'] = opts.entryId;

    return this.http.get<FileParsedContent>(
      `/api/v2/chatbots/${chatbotId}/moodle-content/${courseId}/parsed`,
      { params }
    );
  }

}
