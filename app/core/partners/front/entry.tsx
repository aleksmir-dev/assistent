// app/core/partners/front/entry.tsx
//
// Экран модуля «Партнёры» (/partners).

import { defineModule } from "@neurocad/module-entry";
import { PartnersScreen } from "./ui";

export default PartnersScreen;
defineModule({
  name: "partners",
  title: "Партнёры",
  pages: { "/partners": PartnersScreen },
});
