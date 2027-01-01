// app/core/crm/front/entry.tsx
//
// Экран модуля «CRM» (/crm): клиенты, тариф, заметки.

import { defineModule } from "@neurocad/module-entry";
import { CrmScreen } from "./ui";

export default CrmScreen;
defineModule({
  name: "crm",
  title: "CRM",
  pages: { "/crm": CrmScreen },
});
