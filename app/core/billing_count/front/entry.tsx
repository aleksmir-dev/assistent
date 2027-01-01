// app/core/billing_count/front/entry.tsx
//
// Экран модуля «Личный счёт» (/count).

import { defineModule } from "@neurocad/module-entry";
import { CountScreen } from "./ui";
import { BalanceWidget } from "./widget";

export default CountScreen;
defineModule({
  name: "billing_count",
  title: "Личный счёт",
  pages: { "/billing-count": CountScreen },
  // экран для вкладки в «Профиле пользователя» (слот profile.tabs)
  screens: { billing_count: CountScreen, balance_widget: BalanceWidget },
});
