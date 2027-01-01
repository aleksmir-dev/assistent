// app/core/marketing/front/entry.tsx
//
// Экран модуля «Маркетинг» (/marketing): план по фазам, чек-лист, прогресс.

import { defineModule } from "@neurocad/module-entry";
import { MarketingScreen } from "./ui";

export default MarketingScreen;
defineModule({
  name: "marketing",
  title: "Маркетинг",
  pages: { "/marketing": MarketingScreen },
});
