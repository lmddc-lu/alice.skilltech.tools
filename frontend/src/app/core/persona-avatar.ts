import { ChatbotPersonaType } from '../interfaces/chatbot-i';

// Bundled avatar shown for a persona when the chatbot has no custom avatar.
export function personaAvatarUrl(personaType: ChatbotPersonaType): string {
  switch (personaType) {
    case 'assistant':
      return '/icons/avatar5.png';
    case 'teacher':
      return '/icons/avatar1.png';
    case 'studycompanion':
      return '/icons/avatar2.png';
    case 'custom':
      return '/icons/avatar4.png';
  }
}
