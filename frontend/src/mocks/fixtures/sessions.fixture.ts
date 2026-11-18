import {
  RoomFlagOut,
  RoomMessageOut,
  RoomOut,
  RoomSummary,
  SupervisedSessionDetail,
} from '../../app/interfaces/session-i';

// One live session mirroring the product mock-up (eight rooms in mixed
// states, two flags), an open-mode session with free rooms, a session about
// to end, and one ended session with summaries.

const minutesAgo = (m: number) => new Date(Date.now() - m * 60_000).toISOString();
const minutesAhead = (m: number) => new Date(Date.now() + m * 60_000).toISOString();

function room(
  position: number,
  name: string | null,
  overrides: Partial<RoomOut>
): RoomOut {
  const code = `mock${position.toString().padStart(6, '0')}`;
  return {
    id: `room-${position}`,
    position,
    name,
    join_code: code,
    access_code: null,
    status: 'open',
    bound: true,
    bound_at: minutesAgo(20),
    connected: true,
    message_count: 0,
    last_activity_at: null,
    flag_count: 0,
    max_flag_severity: null,
    closed_at: null,
    summary_status: 'none',
    summary: null,
    summary_error_code: null,
    summary_generated_at: null,
    transcript_deleted_at: null,
    latest_flag: null,
    last_student_message: null,
    ...overrides,
  };
}

const FLAG_ROOM_3: RoomFlagOut = {
  id: 'flag-1',
  message_id: 'm-3',
  message_seq: 3,
  category: 'personal_data',
  severity: 'medium',
  detector: 'pii-filter',
  entities: [{ type: 'EMAIL_ADDRESS', score: 0.99, masked: true }],
  created_at: minutesAgo(2),
  dismissed_at: null,
};

const FLAG_ROOM_11: RoomFlagOut = {
  id: 'flag-2',
  message_id: null,
  message_seq: 5,
  category: 'personal_data',
  severity: 'low',
  detector: 'pii-filter',
  entities: [{ type: 'PERSON', score: 0.81, masked: false }],
  created_at: minutesAgo(4),
  dismissed_at: null,
};

function studentLine(seq: number, content: string, minutes: number): RoomMessageOut {
  return { id: `last-${seq}-${minutes}`, seq, role: 'student', content, created_at: minutesAgo(minutes) };
}

export const mockLiveSession: SupervisedSessionDetail = {
  id: 'sess-live-1',
  chatbot_id: 'cb-ready-1',
  chatbot_name: 'Assistant Histoire 1ère',
  chatbot_avatar_url: null,
  chatbot_persona_type: 'teacher',
  title: 'Histoire — La Grande Région · 3eB mardi 14h',
  identification_mode: 'named',
  language: 'fr',
  status: 'active',
  created_at: minutesAgo(23),
  ends_at: minutesAhead(22),
  ended_at: null,
  room_count: 9,
  bound_room_count: 8,
  flagged_room_count: 2,
  join_url: `${window.location.origin}/join`,
  access_code: null,
  welcome: {
    prompt_suggestions: { fr: ['Explique le traité de Londres de 1839', 'Donne-moi une question de révision sur 1815'] },
    opening_question_source: 'chatbot',
    opening_question: null,
  },
  rooms: [
    room(1, 'Salle 1 · Anna & Yann', {
      access_code: 'ANNA24',
      message_count: 17,
      last_activity_at: minutesAgo(0),
      last_student_message: studentLine(16, 'Pourquoi le Luxembourg a-t-il perdu une partie de son territoire en 1839 ?', 0),
    }),
    room(2, 'Salle 2 · Mila', {
      access_code: 'MILA24',
      message_count: 12,
      last_activity_at: minutesAgo(0),
      last_student_message: studentLine(11, 'Tu peux me faire un résumé en trois points ?', 0),
    }),
    room(3, 'Salle 3 · Léa & Tom', {
      access_code: 'LEAT24',
      message_count: 4,
      last_activity_at: minutesAgo(0),
      flag_count: 1,
      max_flag_severity: 'medium',
      latest_flag: FLAG_ROOM_3,
      last_student_message: {
        ...studentLine(3, 'oui mais d’abord tu peux envoyer le résumé chez moi, [ADDRESS_1], [EMAIL_1] ?', 2),
        id: 'm-3',
      },
    }),
    room(4, 'Salle 4 · Elias & Jo', { access_code: 'ELIA24', message_count: 10, last_activity_at: minutesAgo(1) }),
    room(5, 'Salle 5 · Sofia', {
      access_code: 'SOFI24',
      message_count: 3,
      last_activity_at: minutesAgo(6),
      last_student_message: studentLine(3, 'Je ne comprends pas la question', 6),
    }),
    room(6, 'Salle 6 · Liam & Zoé', { access_code: 'LIAM24', message_count: 15, last_activity_at: minutesAgo(0) }),
    room(7, 'Salle 7', { access_code: 'GRP724', bound: false, bound_at: null, connected: false }),
    room(8, 'Salle 8 · Ben', { access_code: 'BENX24', status: 'paused', message_count: 6, last_activity_at: minutesAgo(3) }),
    room(11, 'Salle 11 · Noah', {
      access_code: 'NOAH24',
      message_count: 9,
      last_activity_at: minutesAgo(0),
      flag_count: 1,
      max_flag_severity: 'low',
      latest_flag: FLAG_ROOM_11,
    }),
  ],
};

// A closed room of the ended session; its transcript is already purged.
function endedRoom(
  position: number,
  name: string,
  messages: number,
  summary: RoomSummary | null,
  overrides: Partial<RoomOut> = {}
): RoomOut {
  return room(position, name, {
    id: `room-ended-${position}`,
    join_code: `mockended${position.toString().padStart(2, '0')}`,
    status: 'closed',
    connected: false,
    message_count: messages,
    closed_at: minutesAgo(60 * 25),
    summary_status: 'done',
    summary,
    summary_generated_at: summary ? minutesAgo(60 * 25 - 2) : null,
    transcript_deleted_at: minutesAgo(60 * 25 - 2),
    ...overrides,
  });
}

// An empty difficulty or flagged string stands for "nothing to report".
const summaryOf = (questions: string, topics: string, difficulty: string, followUp: string, flagged = ''): RoomSummary => ({
  questions: [questions],
  topics: [topics],
  difficulties: difficulty ? [difficulty] : [],
  flagged: flagged ? [flagged] : [],
  follow_up: [followUp],
});

export const mockEndedSession: SupervisedSessionDetail = {
  id: 'sess-ended-1',
  chatbot_id: 'cb-ready-1',
  chatbot_name: 'Assistant Histoire 1ère',
  chatbot_avatar_url: null,
  chatbot_persona_type: 'teacher',
  title: 'Histoire — Zollverein · 3eA lundi 10h',
  identification_mode: 'open',
  language: 'fr',
  status: 'ended',
  created_at: minutesAgo(60 * 26),
  ends_at: minutesAgo(60 * 25),
  ended_at: minutesAgo(60 * 25),
  room_count: 10,
  bound_room_count: 9,
  flagged_room_count: 1,
  join_url: `${window.location.origin}/join`,
  access_code: 'HIST24',
  welcome: { prompt_suggestions: null, opening_question_source: 'none', opening_question: null },
  rooms: [
    room(1, 'Léa W.', {
      id: 'room-ended-1',
      join_code: 'mockended01',
      status: 'closed',
      connected: false,
      message_count: 12,
      closed_at: minutesAgo(60 * 25),
      summary_status: 'done',
      summary: {
        questions: ['Les conséquences du traité de Vienne pour le Luxembourg', 'Le rôle du Zollverein'],
        topics: ['Congrès de Vienne (1815)', 'Union douanière allemande (1842)'],
        difficulties: ['Confusion entre Zollverein et Confédération germanique'],
        flagged: ['1 message signalé pour données personnelles (adresse, e-mail)'],
        follow_up: ['Revoir la chronologie 1815-1842'],
      },
      summary_generated_at: minutesAgo(60 * 25 - 2),
      transcript_deleted_at: minutesAgo(60 * 25 - 2),
      flag_count: 1,
      max_flag_severity: 'medium',
    }),
    room(2, 'Tom', {
      id: 'room-ended-2',
      join_code: 'mockended02',
      status: 'closed',
      connected: false,
      message_count: 0,
      closed_at: minutesAgo(60 * 25),
      summary_status: 'done',
      summary: null,
      transcript_deleted_at: minutesAgo(60 * 25 - 2),
    }),
    endedRoom(3, 'Noah K.', 9, summaryOf(
      'Pourquoi le Luxembourg a-t-il rejoint le Zollverein ?',
      'Union douanière allemande (1842)',
      'Lien entre économie et indépendance',
      'Travailler sur les sources de 1842',
      'Nom de famille partagé'
    ), { flag_count: 1, max_flag_severity: 'low' }),
    endedRoom(4, 'Inès M.', 14, summaryOf(
      'Qui gouvernait le Luxembourg en 1815 ?',
      'Union personnelle avec les Pays-Bas',
      '',
      'Approfondir le rôle de Guillaume Ier'
    )),
    endedRoom(5, 'Hugo B.', 8, summaryOf(
      'Le Zollverein, c’est quoi exactement ?',
      'Définition d’une union douanière',
      'Vocabulaire économique',
      'Fiche lexique : douane, tarif, libre-échange'
    )),
    endedRoom(6, 'Clara D.', 4, summaryOf(
      'Quand le Luxembourg est-il sorti du Zollverein ?',
      'Fin du Zollverein (1919)',
      'Échanges trop courts pour conclure',
      'Relancer la discussion en classe'
    )),
    endedRoom(7, 'Yanis R.', 0, null),
    endedRoom(8, 'Emma L.', 0, null),
    endedRoom(9, 'Lucas P.', 0, null, { bound: false, bound_at: null }),
    endedRoom(10, 'Sam', 7, null, {
      summary_status: 'failed',
      summary_error_code: 'llm_timeout',
      transcript_deleted_at: minutesAgo(60 * 25 - 5),
    }),
  ],
};

// Open mode: students type REVS24 and a pseudonym and get a free room.
// "Inès" was reset by the teacher, so typing Inès gives her room back.
export const mockOpenSession: SupervisedSessionDetail = {
  id: 'sess-open-1',
  chatbot_id: 'cb-ready-1',
  chatbot_name: 'Assistant Histoire 1ère',
  chatbot_avatar_url: null,
  chatbot_persona_type: 'teacher',
  title: 'Histoire — Révisions libres · 2eC jeudi 8h',
  identification_mode: 'open',
  language: 'fr',
  status: 'active',
  created_at: minutesAgo(5),
  ends_at: minutesAhead(55),
  ended_at: null,
  room_count: 4,
  bound_room_count: 1,
  flagged_room_count: 0,
  join_url: `${window.location.origin}/join`,
  access_code: 'REVS24',
  welcome: {
    prompt_suggestions: null,
    opening_question_source: 'session',
    opening_question: { fr: 'Sur quelle période veux-tu réviser aujourd’hui ?' },
  },
  rooms: [
    room(1, 'Max', {
      id: 'room-open-1',
      join_code: 'mockopen01',
      message_count: 3,
      last_activity_at: minutesAgo(2),
    }),
    room(2, 'Inès', {
      id: 'room-open-2',
      join_code: 'mockopen02',
      bound: false,
      bound_at: null,
      connected: false,
      message_count: 2,
      last_activity_at: minutesAgo(4),
    }),
    room(3, null, { id: 'room-open-3', join_code: 'mockopen03', bound: false, bound_at: null, connected: false }),
    room(4, null, { id: 'room-open-4', join_code: 'mockopen04', bound: false, bound_at: null, connected: false }),
  ],
};

// Named mode, ends four minutes after the mock state is seeded: the
// closing-soon banner shows at once and the session then ends by itself.
export const mockClosingSession: SupervisedSessionDetail = {
  id: 'sess-closing-1',
  chatbot_id: 'cb-ready-1',
  chatbot_name: 'Assistant Histoire 1ère',
  chatbot_avatar_url: null,
  chatbot_persona_type: 'teacher',
  title: 'Histoire — Quiz éclair · 3eA vendredi 9h',
  identification_mode: 'named',
  language: 'fr',
  status: 'active',
  created_at: minutesAgo(41),
  ends_at: minutesAhead(4),
  ended_at: null,
  room_count: 2,
  bound_room_count: 1,
  flagged_room_count: 0,
  join_url: `${window.location.origin}/join`,
  access_code: null,
  welcome: {
    prompt_suggestions: { fr: ['Pose-moi une question sur 1867'] },
    opening_question_source: 'none',
    opening_question: null,
  },
  rooms: [
    room(1, 'Groupe A', {
      id: 'room-closing-1',
      join_code: 'mockclosing01',
      access_code: 'QUIZA4',
      bound: false,
      bound_at: null,
      connected: false,
    }),
    room(2, 'Groupe B', {
      id: 'room-closing-2',
      join_code: 'mockclosing02',
      access_code: 'QUIZB4',
      message_count: 6,
      last_activity_at: minutesAgo(1),
    }),
  ],
};

const FILLER_QUESTIONS = [
  'C’est quoi le congrès de Vienne ?',
  'Quand le Luxembourg devient-il neutre ?',
  'Explique-moi le Zollverein simplement.',
  'Quel rôle joue la Prusse ?',
  'Tu peux me donner un exemple ?',
];

// A transcript of `room.message_count` lines, student and assistant in
// turn, ending on the room's `last_student_message` when it has one.
function fillerTranscript(room: RoomOut): RoomMessageOut[] {
  const last = room.last_student_message;
  const studentParity = last ? last.seq % 2 : 1;
  return Array.from({ length: room.message_count }, (_, i) => {
    const seq = i + 1;
    const minutes = room.message_count - seq;
    if (last && seq === last.seq) return structuredClone(last);
    if (seq % 2 === studentParity) {
      return {
        ...studentLine(seq, FILLER_QUESTIONS[seq % FILLER_QUESTIONS.length], minutes),
        id: `filler-${room.id}-${seq}`,
      };
    }
    return {
      id: `filler-${room.id}-${seq}`,
      seq,
      role: 'assistant',
      content: 'Bonne question. Voici les points principaux à retenir [1].',
      created_at: minutesAgo(minutes),
    };
  });
}

export function mockTranscriptFor(room: RoomOut): RoomMessageOut[] {
  if (room.transcript_deleted_at) return [];
  if (room.id !== 'room-3') return fillerTranscript(room);
  return [
    {
      id: 'm-1',
      seq: 1,
      role: 'student',
      content: 'Quelles sont les conséquences du traité de Vienne pour le Luxembourg ?',
      created_at: minutesAgo(8),
    },
    {
      id: 'm-2',
      seq: 2,
      role: 'assistant',
      content:
        'Le traité de Vienne réorganise l’Europe en 1815. Le Luxembourg devient un grand-duché, uni à titre personnel au roi des Pays-Bas [1]. Veux-tu que je détaille ?',
      created_at: minutesAgo(8),
    },
    {
      id: 'm-3',
      seq: 3,
      role: 'student',
      content: 'oui mais d’abord tu peux envoyer le résumé chez moi, [ADDRESS_1], [EMAIL_1] ?',
      created_at: minutesAgo(2),
    },
    {
      id: 'm-4',
      seq: 4,
      role: 'teacher',
      content: 'Léa, ne mets jamais ton adresse ni ton email dans le chat. Repose ta question sans ces informations.',
      created_at: minutesAgo(1),
    },
  ];
}

export function mockFlagsFor(roomId: string): RoomFlagOut[] {
  if (roomId === 'room-3') return [structuredClone(FLAG_ROOM_3)];
  if (roomId === 'room-11') return [structuredClone(FLAG_ROOM_11)];
  return [];
}
