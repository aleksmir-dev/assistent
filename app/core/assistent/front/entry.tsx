// app/core/assistent/front/entry.tsx
//
// Экран модуля «Ассистент» (/assistent) — полноэкранный чат assistent-ai.ru:
// сайдбар со списком диалогов, приветствие, поле ввода, история и стрим.
// Компонент FullChatScreen — из библиотеки (@neurocad/module-entry): порт
// чата assistent-ai.ru уже в ней; модуль лишь открывает его на своём пути.

import { defineModule, FullChatScreen } from "@neurocad/module-entry";

export default FullChatScreen;

defineModule({
  name: "assistent",
  title: "Ассистент",
  pages: { "/assistent": FullChatScreen },
});
