// app/core/analytics/front/entry.tsx
//
// Экран модуля «Веб-аналитика» (/analytics): дашборд, трафик, источники.

import { defineModule } from "@neurocad/module-entry";
import { AnalyticsScreen } from "./ui";

export default AnalyticsScreen;
defineModule({
  name: "analytics",
  title: "Веб-аналитика",
  pages: { "/analytics": AnalyticsScreen },
});
