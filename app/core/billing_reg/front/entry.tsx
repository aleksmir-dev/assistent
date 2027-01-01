// app/core/billing_reg/front/entry.tsx
//
// Экран модуля «Биллинг» (/billing): баланс, история, промокод.

import { defineModule } from "@neurocad/module-entry";
import { BillingScreen } from "./ui";

export default BillingScreen;
defineModule({
  name: "billing_reg",
  title: "Биллинг",
  pages: { "/billing": BillingScreen },
  // экран для вкладки в «Профиле пользователя» (слот profile.tabs)
  screens: { billing_reg: BillingScreen },
});
