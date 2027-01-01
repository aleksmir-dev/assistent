// app/core/integrations/front/entry.tsx
//
// Экран модуля «Интеграции» (/integrations).

import { defineModule } from "@neurocad/module-entry";
import { IntegrationsScreen } from "./ui";

export default IntegrationsScreen;
defineModule({
  name: "integrations",
  title: "Интеграции",
  pages: { "/integrations": IntegrationsScreen },
});
