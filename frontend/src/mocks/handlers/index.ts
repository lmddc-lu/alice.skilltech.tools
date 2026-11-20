import { adminHandlers } from './admin.handlers';
import { authHandlers } from './auth.handlers';
import { chatbotHandlers } from './chatbot.handlers';
import { libraryHandlers } from './library.handlers';
import { moodleHandlers } from './moodle.handlers';
import { chatStreamHandler } from './chat-stream.handler';
import { sessionHandlers } from './session.handlers';
import { roomHandlers } from './room.handlers';
import { filePreviewHandlers } from './file-preview.handlers';

export const handlers = [
  ...authHandlers,
  ...adminHandlers,
  chatStreamHandler,
  ...sessionHandlers,
  ...roomHandlers,
  ...filePreviewHandlers,
  ...chatbotHandlers,
  ...libraryHandlers,
  ...moodleHandlers,
];
