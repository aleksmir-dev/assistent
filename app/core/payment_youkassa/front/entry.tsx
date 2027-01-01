// app/core/payments/front/entry.tsx
//
// Экран модуля «Платежи» (/payments).

import { defineModule } from "@neurocad/module-entry";
import { PaymentsScreen } from "./ui";

export default PaymentsScreen;
defineModule({
  name: "payments",
  title: "Платежи",
  pages: { "/payments": PaymentsScreen },
});
