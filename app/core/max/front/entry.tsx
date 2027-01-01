// app/core/max/front/entry.tsx
//
// Экран модуля «Бот MAX» (/max).

import { defineModule } from "@neurocad/module-entry";
import { MaxScreen } from "./ui";

export default MaxScreen;
defineModule({
  name: "max",
  title: "Бот MAX",
  pages: { "/max": MaxScreen },
});
