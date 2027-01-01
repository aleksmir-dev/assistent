// app/core/agents/front/entry.tsx
//
// Экран модуля «Агенты» (/agents).

import { defineModule } from "@neurocad/module-entry";
import { AgentsScreen } from "./ui";

export default AgentsScreen;
defineModule({
  name: "agents",
  title: "Агенты",
  pages: { "/agents": AgentsScreen },
});
