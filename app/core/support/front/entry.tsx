// app/core/support/front/entry.tsx
//
// Экран модуля «Поддержка» (/support).

import { defineModule } from "@neurocad/module-entry";
import { SupportScreen } from "./ui";

export default SupportScreen;
defineModule({
  name: "support",
  title: "Поддержка",
  pages: { "/support": SupportScreen },
});
