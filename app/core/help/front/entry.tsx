// app/core/help/front/entry.tsx
//
// Экран модуля «База знаний» (/help).

import { defineModule } from "@neurocad/module-entry";
import { HelpScreen } from "./ui";

export default HelpScreen;
defineModule({
  name: "help",
  title: "База знаний",
  pages: { "/help": HelpScreen },
});
