// app/core/neurocad_billing/front/entry.tsx — экран «Тариф»
// Вкладка в «Профиле пользователя» (слот profile.tabs) — экран выбора тарифа.

import { defineModule } from "@neurocad/module-entry";
import { TariffScreen } from "./ui";
import { TariffWidget } from "./widget";

export default TariffScreen;

defineModule({
  name: "neurocad_billing",
  title: "Тарифы Нейрокад",
  pages: { "/neurocad-billing": TariffScreen, "/tariffs": TariffScreen },
  screens: { neurocad_billing: TariffScreen, tariff_widget: TariffWidget },
});
